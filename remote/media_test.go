package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"math"
	"net"
	"os"
	"os/exec"
	"testing"
	"time"
)

func mediaCommand(t *testing.T, data []byte, name string, args ...string) []byte {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, name, append([]string{"-v", "error"}, args...)...)
	cmd.Stdin = bytes.NewReader(data)
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil || stderr.Len() != 0 {
		t.Fatalf("%s failed (%v): %s", name, err, &stderr)
	}
	return out
}

// Each clip holds eight H.264 frames and a distinct Opus tone. Decoding the
// returned payload also detects a channel mix-up hidden by equal frame sizes.
func checkClip(t *testing.T, data []byte, hz int) {
	t.Helper()
	meta := mediaCommand(t, data, "ffprobe", "-count_frames", "-show_entries",
		"stream=codec_name,width,height,nb_read_frames", "-of", "json", "pipe:0")
	var report struct {
		Streams []struct {
			Codec         string `json:"codec_name"`
			Width, Height int
			Frames        string `json:"nb_read_frames"`
		}
	}
	if err := json.Unmarshal(meta, &report); err != nil || len(report.Streams) != 2 {
		t.Fatalf("unreadable tracks: %s", meta)
	}
	video := report.Streams[0]
	if video.Codec != "h264" || video.Width != 2688 || video.Height != 1520 ||
		video.Frames != "8" || report.Streams[1].Codec != "opus" {
		t.Fatalf("unexpected received media: %s", meta)
	}
	pcm := mediaCommand(t, data, "ffmpeg", "-nostdin", "-xerror", "-i", "pipe:0",
		"-map", "0:a:0", "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1")
	if len(pcm) < 5600 {
		t.Fatal("missing decoded audio")
	}
	// Count rising zero crossings over 200 ms away from codec padding.
	pcm = pcm[1600:4800]
	cycles := 0
	var last int16
	for i := 0; i < len(pcm); i += 2 {
		n := int16(binary.LittleEndian.Uint16(pcm[i:]))
		if last <= 0 && n > 0 {
			cycles++
		}
		last = n
	}
	if math.Abs(float64(hz-5*cycles)) > 10 {
		t.Fatalf("decoded %d Hz on %d Hz channel", 5*cycles, hz)
	}
	t.Logf("2688x1520, 8 decoded H.264 frames, %d Hz Opus", cycles*5)
}

// This exercises the candidate's actual tsnet TCP and UDP paths in isolation,
// not a browser's WebRTC decoder. The media server is a loopback UDP echo.
func TestUpdateMedia(t *testing.T) {
	if testing.Short() {
		t.Skip("local media integration")
	}
	for _, tool := range []string{"ffmpeg", "ffprobe"} {
		if _, err := exec.LookPath(tool); err != nil {
			if os.Getenv("CI") == "true" {
				t.Fatal(err)
			}
			t.Skip(err)
		}
	}
	var clips, received [4][]byte
	tones := [4]int{500, 750, 1000, 1250}
	longest := 0
	for i, hz := range tones {
		clips[i] = mediaCommand(t, nil, "ffmpeg", "-nostdin", "-f", "lavfi", "-i",
			"color=blue:size=2688x1520:rate=20", "-f", "lavfi", "-i",
			fmt.Sprintf("sine=frequency=%d:sample_rate=48000", hz), "-t", "0.4",
			"-c:v", "libx264", "-threads:v", "1", "-preset", "ultrafast", "-tune", "zerolatency",
			"-pix_fmt", "yuv420p", "-c:a", "libopus", "-b:a", "48k", "-f", "mpegts", "pipe:1")
		longest = max(longest, len(clips[i]))
	}
	exerciseTailnet(t, func(conns [4]net.Conn) {
		// Six MPEG-TS packets fit in a single datagram inside the tailnet.
		const size = 6 * 188
		for offset := 0; offset < longest; offset += size {
			for i, conn := range conns {
				if offset >= len(clips[i]) {
					continue
				}
				payload := clips[i][offset:min(offset+size, len(clips[i]))]
				if n, err := conn.Write(payload); err != nil || n != len(payload) {
					t.Fatalf("failed sending channel %d: %v", i, err)
				}
			}
			for i, conn := range conns {
				if offset >= len(clips[i]) {
					continue
				}
				var packet [size + 1]byte
				n, err := conn.Read(packet[:])
				if err != nil || n > size {
					t.Fatalf("lost channel %d: %v", i, err)
				}
				received[i] = append(received[i], packet[:n]...)
			}
		}
	})
	for i, data := range received {
		if !bytes.Equal(data, clips[i]) {
			t.Fatalf("changed payload on channel %d", i)
		}
		checkClip(t, data, tones[i])
	}
}
