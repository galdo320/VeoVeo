"""Measure visible four-camera playback at each speed on a loopback recorder.

Set VEO_TEST_FULL_SIZE=1 for 2688×1520 AAC recordings and VEOVEO_TEST_WEBKIT=1
for WebKit, or run python -m testlab.browser_speed with Chrome.
"""
from contextlib import ExitStack
import os

from playwright.sync_api import sync_playwright
from testlab.browser_past_grid import HEIGHT, WIDTH, lab


def review_alert(page, start, *, scan=False):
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
    for rate in ((8, 16, 2, 1) if scan else (3, 4, 2.5, 1.5, 1)):
        if scan:
            movie.evaluate('v=>{v.pause();v.currentTime=3/reviewScale(v)}')
            page.wait_for_function("!document.querySelector('.eventMovie video').seeking")
        picker.select_option(str(rate))
        if scan:
            page.wait_for_function("""r=>{
                const v=document.querySelector('.eventMovie video');
                return v.paused&&v.readyState>=2&&!v.seeking&&Math.abs(reviewSeconds(v)-3)<.15&&
                  reviewScale(v)===(reviewWebKit()?(r>4?8:2):1)&&v.playbackRate*reviewScale(v)===r;
            }""", arg=rate)
            shown = movie.evaluate("""async v=>{
                const begin=performance.now();
                const frame=new Promise(resolve=>{
                    // Measure the first picture *presented after play*.
                    // WebKit can deliver a pre-seek callback after play
                    // when seeking between two rates on the same movie.
                    function check(_,m){
                      if(m.expectedDisplayTime<begin){
                        v.requestVideoFrameCallback(check);
                        return;
                      }
                      const ctx=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
                      ctx.drawImage(v,0,0,240,24,0,0,240,24);
                      const row=ctx.getImageData(12,12,217,1).data;
                      let q=0;
                      for(let i=0;i<8;i++)if(row[(i+2)*24*4]>128)q|=1<<i;
                      resolve([m.mediaTime*reviewScale(v),row[0]<120?-1:q/4-1,reviewSeconds(v)]);
                    }
                    v.requestVideoFrameCallback(check);
                });
                await v.play();
                const times=await Promise.race([frame,new Promise(done=>setTimeout(()=>done([-1,-1,-1]),1500))]);
                return [times,Math.round(performance.now()-begin)];
            }""")
            print(f'Alert {rate}× first frame [[source, picture, clock] seconds, wait ms]',shown,flush=True)
            assert 0<=shown[1]<900 and all(2.8<=v<3.25+rate*(shown[1]+90)/1000 for v in shown[0]),shown
        # Check actual pictures and source time independently of the player's rate.
        visible, maximum, offset, first, last = movie.evaluate("""async v=>{
            const ctx=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
            const markers=[];
            const label=document.querySelector('#eventClock'),start=Number(v.dataset.begin);
            const begin=performance.now();
            do{
              ctx.drawImage(v,0,0,240,24,0,0,240,24);
              const row=ctx.getImageData(12,12,217,1).data;
              if(row[0]<120 || row[1]>110 || row[2]>110)throw Error('Wrong or missing frame in alert');
              let q=0;
              for(let i=0;i<8;i++)if(row[(i+2)*24*4]>128)q|=1<<i;
              const at=reviewSeconds(v);
              if(eventFrames.has(v)){
                if(label.hidden||label.textContent!==timeOf(start+Math.round(at*1000),true))
                  throw Error('Activity timestamp does not match the presented frame');
                // Check the decode pipeline independently of the visible
                // clock. A stalled notification cannot pass on old pixels.
                const lag=Math.abs(v.currentTime-at/reviewScale(v))/v.playbackRate;
                if(!Number.isFinite(lag)||lag>.55)throw Error('Stale Activity frame');
              }
              if(q!==markers.at(-1)?.[1])markers.push([performance.now(),q,at]);
              await new Promise(resolve=>setTimeout(resolve,50));
            }while(performance.now()-begin<1950);
            const a=markers[0],b=markers.at(-1);
            return [Number((250*(b[1]-a[1])/(b[0]-a[0])).toFixed(2)),
                Math.round(Math.max(...markers.slice(1).map(([t],i)=>t-markers[i][0]))),
                Math.round(b[1]*250-1000-b[2]*1000),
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


def exercise(page, url, password, starts, *, scan=False):
    errors = []
    page.on('console', lambda m: print(m.text,flush=True) if m.text.startswith('rate-check ') else None)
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
    assert picker.evaluate('s=>Array.from(s.options,o=>Number(o.value))') == [.5, 1, 1.5, 2, 2.5, 3, 4, 8, 16]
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
    # A synchronous WebKit canvas read while a new movie clock is waiting
    # for its first presented frame can block the entire page for one second
    # per camera. Track startup separately, including the wait after the tap.
    page.evaluate("""()=>{
        window.rateTap = performance.now();
        document.addEventListener('click', e=>{
          if(e.target.closest('[data-do^="rate:"]'))window.rateTap=performance.now();
        },true);
    }""")
    for rate in ((8, 16, 1, 4) if scan else (.5, 1, 1.5, 2, 2.5, 3, 4)):
        if scan:
            # Each pass needs enough recorded seconds before the end of the fixture.
            page.evaluate("ms=>goTo(ms,true)", start)
            page.wait_for_function("""players.length===4&&players.every(p=>p.ready&&
                (!p.video.paused||p.scanCanvas?.isConnected))""")
        if rate != .5:
            act('speed')
            act('rate:'+str(rate))
        batch = rate>4 or (rate>=2 and os.getenv('VEOVEO_TEST_WEBKIT')=='1')
        page.wait_for_function("""([r,batch])=>ui.playing && ui.speed===r && players.length===4 &&
            players.every(p=>p.ready && !p.dead && !p.error && (batch ?
              p.video.paused && p.video.muted && p.scanCanvas?.isConnected && p.scannedAt===ui.seek :
              !p.video.paused && !p.scanCanvas && p.video.playbackRate*reviewScale(p.video)===r && !p.video.seeking))""", arg=[rate,batch])
        presented = page.evaluate("""batch=>Promise.all(players.map(p=>new Promise(resolve=>{
            const v=p.video;
            if(batch){
                const before=p.scannedAt, edge=p.end, prepared=p.next;
                function shownBatch(){
                    const elapsed=Math.round(performance.now()-rateTap);
                    if(elapsed>=1600)return resolve(-1);
                    const current=p.dead?players.find(q=>q.c.id===p.c.id):p;
                    if(!current||current.dead||current.error||current.video.error||!ui.playing||
                       (p.dead&&(!prepared||current.video!==prepared||current.base>edge||
                                  current.end<=edge||ui.seek<edge)))return resolve(-2);
                    if(current.ready&&!current.scanHidden&&!current.clearGap&&current.video.paused&&
                       current.video.muted&&current.scanCanvas?.isConnected&&
                       current.scanCanvas.getBoundingClientRect().width&&
                       current.scannedAt>before&&current.scannedAt===ui.seek)return resolve(elapsed);
                    requestAnimationFrame(shownBatch);
                }
                shownBatch();
                return;
            }
            // Follow a real preloaded handoff. A frame callback registered
            // on a detached video is never called. Keep the original
            // stopwatch, reject unrelated replacements and check the rate.
            let feed=p, media=v, ticket, poll, done=false;
            const deadline=setTimeout(()=>finish(-1),1600);
            function finish(value){
                if(done)return;
                done=true;
                clearTimeout(deadline);
                cancelAnimationFrame(poll);
                media.cancelVideoFrameCallback(ticket);
                resolve(value);
            }
            const edge=p.end, prepared=p.next;
            function follow(){
                if(done||feed===p&&!p.dead)return;
                if(feed!==p){
                    if(feed.dead)finish(-2);
                    return;
                }
                const next=players.find(q=>q.c.id===p.c.id);
                if(!prepared||!next||next.error||next.dead||next.video!==prepared||
                    next.base>edge||next.end<=edge||ui.seek<edge)return finish(-2);
                media.cancelVideoFrameCallback(ticket);
                feed=next;
                media=prepared;
                ticket=media.requestVideoFrameCallback(shown);
            }
            function monitor(){
                follow();
                if(!done)poll=requestAnimationFrame(monitor);
            }
            function shown(_,frame){
                if(done)return;
                if(feed.dead){follow();return;}
                if(!feed.ready||media.seeking||media.paused||media.ended||
                   feed.waitingForStart||feed.clearGap||frame.presentedFrames<1){
                    ticket=media.requestVideoFrameCallback(shown);
                    return;
                }
                if(!media.isConnected||feed.error||media.error||!ui.playing||
                    media.playbackRate*reviewScale(media)!==ui.speed)return finish(-3);
                finish(Math.round(performance.now()-rateTap));
            }
            ticket=media.requestVideoFrameCallback(shown);
            poll=requestAnimationFrame(monitor);
        })))""",batch)
        print(f'{rate}× first frame after selection ms',presented,flush=True)
        assert len(presented)==4 and all(0<=t<1600 for t in presented)
        # Read the quarter-second counters burned into the pictures. Record
        # frame delivery gaps even across replacements of a video element.
        stats = page.evaluate("""async ([rate,gridWidth,batch])=>{
            const reads={}, ctx=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
            // WebKit can finish a file before or after setting paused, ahead
            // of dispatching ended. Require the prepared replacement to
            // be playing at speed by the next poll, even at the end of a run.
            function checkPlayback(r,p,now){
              const v=p.video, previous=r.boundary;
              r.boundary=null;
              function mismatch(why){
                r.wrong++;
                console.warn('rate-check',JSON.stringify({
                  why,id:p.c.id,rate,at:Math.round(now),base:p.base-p.segmentStart,requested:ui.seek-p.base,
                  media:Math.round(reviewSeconds(v)*1000),end:p.end-p.base,actual:v.playbackRate*reviewScale(v),
                  paused:v.paused,ended:v.ended,ready:v.readyState,scale:reviewScale(v),
                  prepared:p.prepared??false,next:p.next?.readyState,previousNext:previous?.next===v,
                  elapsed:previous?Math.round(now-previous.at):0
                }));
              }
              if(batch){
                if(ui.speed!==rate||!ui.playing||p.error||v.error||p.dead||!v.paused||!v.muted||
                   !p.scanCanvas?.isConnected||!p.scanCanvas.getBoundingClientRect().width||
                   p.scannedAt!==ui.seek)mismatch('missing-batch');
                return;
              }
              // Silent tiles may briefly adjust their decoder to converge
              // on the shared clock. Check the actual correction steps and
              // their duration separately from the visible counter below.
              const actual=v.playbackRate*reviewScale(v);
              const amount=Math.abs(actual/rate-1);
              const aligning=p.trimming&&v.muted&&!v.paused&&!v.ended&&p.c.id!==ui.sound&&p.joinedWall&&
                  !p.smoothWindow&&!p.nativeWebKit&&rate>1&&rate<=4&&
                  [.025,.055,.10].some(step=>Math.abs(step-amount)<1e-6);
              if(actual===rate)r.correction=null;
              else if(aligning){
                r.correction??=now;
                r.adjustments++;
                r.longest=Math.max(r.longest,now-r.correction);
              }
              if(!ui.playing || ui.speed!==rate || p.error || v.error || p.dead ||
                 (actual!==rate&&(!aligning||r.longest>1600))){
                mismatch('wrong-rate');
              }else if(previous){
                if(now-previous.at>160 || v!==previous.next || v===previous.video ||
                   v.paused || v.ended || p.base+reviewSeconds(v)*1000<=previous.end)
                  mismatch('missed-boundary');
              }else if(v.paused || v.ended){
                if(v.ended && p.prepared && p.next && !p.next.error &&
                   Math.abs(p.base+reviewSeconds(v)*1000-p.end)<=30)
                  r.boundary={video:v,next:p.next,at:now,end:p.end};
                else mismatch('unexpected-pause');
              }
            }
            function sample(){
              for(const p of players){
                const v=p.video;
                const r=reads[p.c.id]??={at:[],maxDelay:0,wrong:0,adjustments:0,longest:0};
                if(!p.ready || (!p.scanCanvas&&(v.readyState<2||v.seeking)) || p.error){
                  if(r.boundary || p.error || v.error){
                    r.wrong++;
                    console.warn('rate-check','unready',p.c.id,p.ready,v.readyState,v.seeking);
                  }
                  continue;
                }
                checkPlayback(r,p,performance.now());
                const source=p.scanCanvas||v;
                const ratio=p.scanCanvas?p.scanCanvas.width/gridWidth:1;
                ctx.drawImage(source,0,0,240*ratio,24*ratio,0,0,240,24);
                const row=ctx.getImageData(12,12,217,1).data;
                const code=(row[0]>120?1:0)+(row[1]>120?2:0)+(row[2]>120?4:0);
                if(code!==({north:1,south:2,west:4,east:3})[p.c.id] || row[24*4]>120)
                  throw Error('Missing frame, wrong date or wrong camera in grid');
                let q=0;
                for(let i=0;i<8;i++)if(row[(i+2)*24*4]>128)q|=1<<i;
                const at=performance.now(), last=r.at.at(-1), ms=p.segmentStart+q*250;
                if(last && last[1]===ms)continue;
                if(last)r.maxDelay=Math.max(r.maxDelay,Math.round(at-last[0]));
                r.at.push([at,ms,ms-ui.seek]);
              }
            }
            const start=performance.now();
            do{sample();await new Promise(resolve=>setTimeout(resolve,55));}
            while(performance.now()-start<3200);
            if(Object.values(reads).some(r=>r.boundary))sample();
            const unsettled=new Map(Object.entries(reads).filter(([,r])=>r.correction!=null));
            while(unsettled.size){
              for(const [id,r] of unsettled){
                const p=players.find(q=>q.c.id===id), now=performance.now();
                if(!p||!p.ready||now-r.correction>1600)r.wrong++;
                else checkPlayback(r,p,now);
                if(r.wrong||r.correction===null)unsettled.delete(id);
              }
              if(unsettled.size)await new Promise(resolve=>setTimeout(resolve,40));
            }
            return Object.values(reads).map(r=>{
              if(r.boundary)r.wrong++;
              if(r.adjustments)console.log('rate-check','silent alignment',rate,r.adjustments,Math.round(r.longest));
              const a=r.at[0],b=r.at.at(-1);
              return [Number(((b[1]-a[1])/(b[0]-a[0])).toFixed(2)),r.maxDelay,r.wrong,
                Math.round(b[0]-a[0]),b[2],
                r.at.map(x=>Math.abs(x[2])).sort((x,y)=>x-y)[Math.floor(r.at.length/2)]];
            });
        }""", [rate, WIDTH, batch])
        print(f'{rate}× [visible rate, longest counter interval ms, wrong rate, duration ms, paired offset ms, median absolute offset ms]',
              stats, flush=True)
        assert len(stats) == 4
        for visible, interval, wrong, duration, delta, median in stats:
            assert abs(visible-rate) <= max(.17, rate*.14) and duration>2000, stats
            assert not wrong and interval < (550 if rate>2 else 850), stats
            # Each counter is rounded down to a quarter of a source second.
            # Compare at presentation, before the sampler's next 55 ms wait.
            if rate <= 4:
                assert abs(delta) < 1200 and median < 1200, stats
            else:
                assert abs(delta) < 250+150*rate and median < 250+100*rate, stats
    act('live')
    page.wait_for_function('ui.seek===null && ui.speed===1')
    review_alert(page, starts[1]['north']+1000, scan=scan)
    assert not errors, errors
    print(f'PASS · four {WIDTH}×{HEIGHT} feeds, paused controls, full screen, visible rates and reset')


if __name__ == '__main__':
    with ExitStack() as stack:
        url, password, _, starts, *_ = lab(stack)
        pw = stack.enter_context(sync_playwright())
        browser = pw.webkit.launch() if os.getenv('VEOVEO_TEST_WEBKIT') == '1' else pw.chromium.launch(
            channel='chrome', args=['--mute-audio'])
        stack.callback(browser.close)
        exercise(browser.new_page(viewport={'width': 1540, 'height': 940}), url, password, starts,
                 scan=os.getenv('VEO_TEST_FAST_SCAN') == '1')
