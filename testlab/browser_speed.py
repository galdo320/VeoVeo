"""Measure visible four-camera playback at each speed on a loopback recorder.

Set VEO_TEST_FULL_SIZE=1 for 2688×1520 AAC recordings and VEOVEO_TEST_WEBKIT=1
for WebKit, or run python -m testlab.browser_speed with Chrome.
"""
from contextlib import ExitStack
import os

from playwright.sync_api import sync_playwright
from testlab.browser_past_grid import HEIGHT, WIDTH, lab


def review_alert(page, start):
    page.evaluate("navigate('events')")
    page.wait_for_function("ui.page==='events' && players.length===0")
    page.evaluate("""start=>eventDetail({id:90,cam:'north',kind:'motion',start_ms:start,
        dur:42,clip_ms:45000})""", start)
    picker = page.locator('#eventSpeed')
    movie = page.locator('.eventMovie video')
    page.wait_for_function("!document.querySelector('#eventSpeed').disabled")
    href = page.locator('a.eventDownload').get_attribute('href')
    assert 'download=1' in href
    movie.evaluate('v=>{v.pause();v.currentTime=4}')
    page.wait_for_function("!document.querySelector('.eventMovie video').seeking")
    picker.select_option('3')
    page.wait_for_function("""()=>{
        const v=document.querySelector('.eventMovie video');
        return reviewScale(v)===(reviewWebKit()?2:1) && v.readyState>=2 && !v.seeking &&
            v.playbackRate*reviewScale(v)===3 && v.paused && Math.abs(reviewSeconds(v)-4)<.1;
    }""")
    assert picker.input_value() == '3'
    assert movie.evaluate('v=>v.muted')
    # The first drawImage immediately after a WebKit seek can return an
    # empty surface. Require an actual presented frame before starting the
    # stopwatch. A blank can never be interpreted as a counter of zero.
    first = movie.evaluate("""async v=>{
        const start=performance.now();
        const first=new Promise(resolve=>v.requestVideoFrameCallback((_,m)=>resolve(m.mediaTime)));
        await v.play();
        const at=await Promise.race([first,new Promise(resolve=>setTimeout(()=>resolve(-1),1800))]);
        return [reviewScale(v)*at,Math.round(performance.now()-start)];
    }""")
    print('First presented alert frame [source seconds, wait ms]', first, flush=True)
    assert 3.7<=first[0]<5.25 and first[1]<1800
    for rate in (3, 4, 2.5, 1.5, 1):
        picker.select_option(str(rate))
        # Check actual pictures and source time independently of the player's rate.
        visible, maximum, offset, first, last = movie.evaluate("""async v=>{
            const ctx=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
            const markers=[];
            const begin=performance.now();
            do{
              ctx.drawImage(v,0,0,240,24,0,0,240,24);
              const row=ctx.getImageData(12,12,217,1).data;
              if(row[0]<120 || row[1]>110 || row[2]>110)throw Error('Wrong or missing frame in alert');
              let q=0;
              for(let i=0;i<8;i++)if(row[(i+2)*24*4]>128)q|=1<<i;
              if(q!==markers.at(-1)?.[1])markers.push([performance.now(),q]);
              await new Promise(resolve=>setTimeout(resolve,50));
            }while(performance.now()-begin<1950);
            const a=markers[0],b=markers.at(-1);
            return [Number((250*(b[1]-a[1])/(b[0]-a[0])).toFixed(2)),
                Math.round(Math.max(...markers.slice(1).map(([t],i)=>t-markers[i][0]))),
                Math.round(b[1]*250-1000-reviewSeconds(v)*1000),
                [Math.round(a[0]-begin),a[1]], [Math.round(b[0]-begin),b[1]]];
        }""")
        print(f'Alert {rate}× visible {visible}×, longest counter interval {maximum} ms, offset {offset} ms', flush=True)
        assert abs(visible-rate)<max(.24,.16*rate) and maximum<550 and abs(offset)<650, (first,last)
        assert last[0]-first[0]>1400, (first,last)
    assert href == page.locator('a.eventDownload').get_attribute('href')
    picker.select_option('2.5')
    page.click('dialog [data-do="jump"]')
    page.wait_for_function("ui.page==='live' && ui.seek!==null && ui.speed===2.5 && !modal.open")
    page.wait_for_function("!document.querySelector('.eventMovie video')")


def exercise(page, url, password, starts):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.set_default_timeout(18000)
    page.goto(url)
    page.fill('input[name=password]', password)
    page.click('#login .primary')
    page.wait_for_function('players.length===4 && ui.seek===null')
    act = lambda action: page.locator(f'[data-do="{action}"]:visible').first.click()
    start = max(starts[1].values())+500
    page.evaluate('ms=>goTo(ms,false)', start)
    page.wait_for_function("""([w,h])=>players.length===4 && players.every(p=>
        p.ready && p.video.paused && !p.video.seeking && p.video.videoHeight===h &&
        p.video.videoWidth===w && p.video.readyState>=2)""", arg=[WIDTH, HEIGHT])
    page.evaluate('window.originals=players.map(p=>p.video)')
    act('speed')
    act('rate:1.5')
    act('fullscreen')
    picker = page.locator('.wallControls select.reviewSpeed')
    assert picker.input_value() == '1.5'
    assert picker.evaluate('s=>Array.from(s.options,o=>Number(o.value))') == [.5, 1, 1.5, 2, 2.5, 3, 4]
    picker.select_option('3')
    page.evaluate('changeReviewRate(99)')
    assert page.evaluate("""ms=>!ui.playing && ui.speed===3 && ui.seek===ms &&
        players.every(p=>originals.includes(p.video) && p.video.paused && p.video.playbackRate*reviewScale(p.video)===3)""", start)
    page.click('.wallExit')
    page.wait_for_function("!videoWall")
    assert page.locator('#timeline .speed').inner_text().strip() == '3×'
    act('speed')
    act('rate:0.5')
    act('play')
    page.wait_for_function("players.every(p=>!p.video.paused && p.video.currentTime>0)")
    for rate in (.5, 1, 1.5, 2, 2.5, 3, 4):
        if rate != .5:
            act('speed')
            act('rate:'+str(rate))
        page.wait_for_function("""r=>ui.playing && ui.speed===r && players.length===4 &&
            players.every(p=>p.ready && !p.dead && !p.error && !p.video.paused &&
              p.video.playbackRate*reviewScale(p.video)===r && !p.video.seeking)""", arg=rate)
        # Read the quarter-second counters burned into the pictures. Record
        # frame delivery gaps even across replacements of a video element.
        stats = page.evaluate("""async rate=>{
            const reads={}, ctx=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
            // WebKit can finish a file before or after setting paused, ahead
            // of dispatching ended. Require the prepared replacement to
            // be playing at speed by the next poll, even at the end of a run.
            function checkPlayback(r,p,now){
              const v=p.video, previous=r.boundary;
              r.boundary=null;
              if(!ui.playing || p.error || v.error || p.dead ||
                 v.playbackRate*reviewScale(v)!==rate){
                r.wrong++;
              }else if(previous){
                if(now-previous.at>160 || v!==previous.next || v===previous.video ||
                   v.paused || v.ended || p.base+reviewSeconds(v)*1000<=previous.end)
                  r.wrong++;
              }else if(v.paused || v.ended){
                if(v.ended && p.prepared && p.next && !p.next.error &&
                   Math.abs(p.base+reviewSeconds(v)*1000-p.end)<=30)
                  r.boundary={video:v,next:p.next,at:now,end:p.end};
                else r.wrong++;
              }
            }
            function sample(){
              for(const p of players){
                const v=p.video;
                const r=reads[p.c.id]??={at:[],maxDelay:0,wrong:0};
                if(!p.ready || v.readyState<2 || v.seeking || p.error){
                  if(r.boundary || p.error || v.error)r.wrong++;
                  continue;
                }
                checkPlayback(r,p,performance.now());
                ctx.drawImage(v,0,0,240,24,0,0,240,24);
                const row=ctx.getImageData(12,12,217,1).data;
                let q=0;
                for(let i=0;i<8;i++)if(row[(i+2)*24*4]>128)q|=1<<i;
                const at=performance.now(), last=r.at.at(-1), ms=p.segmentStart+q*250;
                if(last && last[1]===ms)continue;
                if(last)r.maxDelay=Math.max(r.maxDelay,Math.round(at-last[0]));
                r.at.push([at,ms]);
              }
            }
            const start=performance.now();
            do{sample();await new Promise(resolve=>setTimeout(resolve,55));}
            while(performance.now()-start<3200);
            if(Object.values(reads).some(r=>r.boundary))sample();
            return Object.values(reads).map(r=>{
              if(r.boundary)r.wrong++;
              const a=r.at[0],b=r.at.at(-1);
              return [Number(((b[1]-a[1])/(b[0]-a[0])).toFixed(2)),r.maxDelay,r.wrong,
                Math.round(b[0]-a[0]),b[1]-ui.seek];
            });
        }""", rate)
        print(f'{rate}× [visible rate, longest counter interval ms, wrong rate, duration ms, clock offset ms]',
              stats, flush=True)
        assert len(stats) == 4
        for visible, interval, wrong, duration, delta in stats:
            assert abs(visible-rate) <= max(.17, rate*.14) and duration>2000, stats
            assert not wrong and interval < (550 if rate>2 else 850) and abs(delta) < 1200, stats
    act('live')
    page.wait_for_function('ui.seek===null && ui.speed===1')
    review_alert(page, starts[1]['north']+1000)
    assert not errors, errors
    print(f'PASS · four {WIDTH}×{HEIGHT} feeds, paused controls, full screen, visible rates and reset')


if __name__ == '__main__':
    with ExitStack() as stack:
        url, password, _, starts, *_ = lab(stack)
        pw = stack.enter_context(sync_playwright())
        browser = pw.webkit.launch() if os.getenv('VEOVEO_TEST_WEBKIT') == '1' else pw.chromium.launch(
            channel='chrome', args=['--mute-audio'])
        stack.callback(browser.close)
        exercise(browser.new_page(viewport={'width': 1540, 'height': 940}), url, password, starts)
