"""Isolated recorder DB, anonymous templates and simulated overloads."""
from collections import Counter
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import zipfile
from unittest.mock import Mock, patch

from nvr import ai, ai_assets as assets, ai_worker as worker, api, common as C
from testlab import test_api
from testlab.test_vehicle_motion import car, frame


class LocalAnalysis(unittest.TestCase):
    def setUp(self):
        test_api.APIContract.setUp(self)
        self.handler.headers = {'Host':'localhost', 'Origin':'http://localhost',
                                'Content-Type':'application/json'}
        self.db = C.db()
        self.db.execute("INSERT INTO cameras(id,name) VALUES('cam','Camera')")
        self.service = ai.Service()
        for p in (patch.object(api.first_run,'administrator',return_value='admin'),
                  patch.object(assets,'status',return_value='ready'),
                  patch.object(ai,'service',self.service)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.service.stop)

    def event(self, start=100):
        return self.db.execute("INSERT INTO events(cam,start_ms,end_ms) VALUES('cam',?,?)",
                               (start,start+1000)).lastrowid, 'cam', start

    def events(self, label=''):
        return self.handler.api_get('/api/events', {'label':[label]})[1]

    def test_opt_in_and_request_boundaries(self):
        self.assertFalse(any(ai.settings().values()))
        change = dict(action='settings', enabled=True, faces=True, gemma=False)
        with patch.object(self.service,'start') as start:
            self.assertEqual(self.handler.local_ai({**change,'enabled':1})[0],400)
            with patch.object(assets,'status',return_value='missing'):
                self.assertEqual(self.handler.local_ai(change)[0],400)
            for headers in ({'X-VeoVeo-Remote':'1'}, {'Origin':'https://else.invalid'},
                            {'Sec-Fetch-Site':'cross-site'}, {'Content-Type':'text/plain'}):
                with patch.dict(self.handler.headers,headers):
                    self.assertEqual(self.handler.local_ai(change)[0],403)
            start.assert_not_called()
            self.assertEqual(self.handler.local_ai(change)[0],200)
            start.assert_called_once()
            self.assertEqual(ai.settings(),dict(enabled=True,faces=True,gemma=False))
            self.handler.session = lambda: {'user':'viewer'}
            self.assertEqual(self.handler.local_ai()[0],403)

    def test_description_preferences_are_explicit_local_and_not_retroactive(self):
        from nvr import ai_gemma
        C.set_setting('timezone','America/Puerto_Rico')
        self.assertEqual(ai.effective_locale(),'es-PR')
        self.assertEqual(ai.caption_locale(),'')
        change=dict(action='caption_locale',locale='en-GB')
        with patch.dict(self.handler.headers,{'X-VeoVeo-Remote':'1'}):
            self.assertEqual(self.handler.local_ai(change)[0],403)
        for value in ('fr', 'es-XX','es-PR prompt', 'es\n', ['es'], None):
            self.assertEqual(self.handler.local_ai(dict(change,locale=value))[0],400)
        self.assertEqual(self.handler.local_ai(dict(change,extra=True))[0],400)
        with patch.object(self.service,'stop') as stop,patch.object(self.service,'start') as start:
            self.assertEqual(self.handler.local_ai(change)[0],200)
            start.assert_not_called()
            stop.assert_not_called()
        self.assertEqual(self.handler.local_ai()[1]['caption_locale'],'en-GB')
        obj=worker.Analysis(Mock(),'models','runner')
        key=self.event()
        worker.Event(labels={'car'}).store(key)
        with patch.object(ai_gemma,'describe',return_value='Grey car') as mock:
            task = threading.Thread(target=obj.caption,args=(key,[b"x"],True))
            task.start()
            task.join(2)
            self.assertEqual(mock.call_args.kwargs['language'],'en-GB')
        self.assertEqual(self.handler.local_ai(dict(change,locale='es-PR'))[0],200)
        self.assertEqual(self.events('described')[0]['ai']['description'],'Grey car')

    def test_regional_terms_in_a_single_vehicle_crop(self):
        from nvr import ai_gemma as model
        for tag, word in [('es-PR','Carro'),('es-ES','Coche'),('es-AR','Auto')]:
            self.assertEqual(model._regional_text("Vehículo central: coche gris",tag,False),word+' gris')
            self.assertEqual(model._regional_text("Camión verde",tag,False),"Camión verde")
            self.assertEqual(model._regional_text("Coche de bebé",tag,True),"Coche de bebé")
        self.assertEqual(model._regional_text('Gray car','en-GB',False),'Grey car')
        self.assertEqual(model._regional_text('Grey car','en-US',False),'Gray car')
        with self.assertRaises(model.GemmaError):
            model._subject_caption(model._regional_text('Coche estacionado','es-PR',False),False)

    def test_country_names_and_labels(self):
        from nvr import ai_gemma as model
        for code, (es, en) in model.REGIONS.items():
            self.assertIn(es,model._regional_prompt('es-'+code, True))
            self.assertIn(en,model._regional_prompt('en-'+code, False))
        self.assertEqual(model._regional_text('Una persona en el césped.', 'es-PR', True),
                         'Una persona en la grama.')
        self.assertEqual(model._regional_text('Un coche de bebé', 'es-PR', False), 'Un coche de bebé')
        self.assertEqual(model._regional_text('Car, silver', 'en-US', False), 'Silver car')
        self.assertEqual(model._regional_text('Car, gray', 'en-GB', False), 'Grey car')
        self.assertEqual(model._regional_text('Silver sports car', 'en-US', False), 'Silver car')
        self.assertEqual(model._regional_text('El césped mojado', 'es-PR', True), 'El césped mojado')

    def test_model_deletion_is_explicit_local_selective_and_reports_bytes(self):
        from nvr.ai_gemma import BUNDLES
        with tempfile.TemporaryDirectory() as tmp, patch.object(assets, 'root', lambda:Path(tmp)):
            folder = Path(tmp)
            for files in BUNDLES.values():
                for name in files:
                    (folder / name).write_bytes(b'gguf')
            shared = folder / 'runtime.gz'
            shared.write_bytes(b'shared')
            C.set_setting('ai_gemma','1')
            self.assertEqual([m['installed'] for m in assets.model_options()], [8,8])
            action = dict(action='remove_model',model='gemma4b',confirm=True)
            for args in [dict(action,confirm=1),dict(action,confirm=False),dict(action,path='some'),
                         dict(action,model='gemma'),dict(action,model='vision'),dict(action,model=[])]:
                self.assertNotEqual(self.handler.local_ai(args)[0],200)
            with patch.dict(self.handler.headers,{'X-VeoVeo-Remote':'1'}):
                self.assertEqual(self.handler.local_ai(action)[0],403)
            with patch.object(assets,'_busy',True):
                self.assertNotEqual(self.handler.local_ai(action)[0],200)
            with patch.object(self.service,'stop') as stop:
                self.assertEqual(self.handler.local_ai(action)[0],200)
                self.assertEqual([m['installed'] for m in assets.model_options()], [8,0])
                stop.assert_not_called()
            self.assertEqual(shared.read_bytes(),b'shared')
            self.assertTrue(ai.settings()['gemma'])
            self.assertEqual(ai.selected_model(),'gemma')
            self.assertTrue(all((folder/name).exists() for name in BUNDLES['gemma']))

    def test_refuse_model_links_and_partial_cleanup_on_invalid_manifest(self):
        from nvr.ai_gemma import BUNDLES
        with tempfile.TemporaryDirectory() as tmp, patch.object(assets,'root',lambda:Path(tmp)):
            first,second = [Path(tmp)/name for name in BUNDLES['gemma4b']]
            target=Path(tmp)/'shared'
            target.write_bytes(b'TEST')
            first.touch()
            for link in (lambda:second.symlink_to(target),lambda:os.link(target,second)):
                link()
                with self.assertRaises(ValueError):
                    assets.remove_model('gemma4b')
                self.assertTrue(first.exists() and target.exists() and second.exists())
                second.unlink()

    def test_reject_lists_and_gender_guesses_for_subject_captions(self):
        from nvr import ai_gemma as g
        for phrase in ('Persona, objeto, color, forma, espacio, sonido', 'A man by the wall',
                       'Persona, ropa, objeto', 'Person with object.', 'Perro, caja, mesa',
                       'Un hombre con una caja', 'Persona con algo que podría ser una caja de cartón'):
            with self.assertRaises(g.GemmaError):
                g._subject_caption(phrase,True)
        self.assertEqual(g._subject_caption('Persona con una caja.',True),'Persona con una caja.')
        self.assertEqual(g._regional_text('Coches y automóviles', 'es-PR',None), 'Carros y carros')

    def test_model_admission_and_local_selection(self):
        option = dict(id='gemma4b', status='ready', reason='memory')
        select = dict(action='select_model', model='gemma4b')
        change = self.handler.local_ai
        with patch.object(assets,'model_options',return_value=[option]), patch.object(assets,'download') as download:
            self.assertEqual(change(dict(select,model='other'))[0],400)
            self.assertEqual(change(select)[0],400)
            self.assertEqual(change(dict(action='download',component='gemma4b'))[0],400)
            download.assert_not_called()
            self.assertEqual(ai.selected_model(),'gemma')
            option.update(status='missing',reason='')
            self.assertEqual(change(select)[0],400)
            option.update(status='ready')
            with patch.dict(self.handler.headers,{'X-VeoVeo-Remote':'1'}):
                self.assertEqual(change(select)[0],403)
                self.assertEqual(change()[1]['models'],[])
            with patch.object(self.service,'stop') as stop,patch.object(self.service,'start') as start:
                self.assertEqual(change(select)[1]['model'],'gemma4b')
                stop.assert_not_called()
                start.assert_not_called()
                choice=dict(action='settings',enabled=True,faces=False,gemma=True,locale='es-PR')
                self.assertEqual(change(dict(choice,locale='invalid'))[0],400)
                self.assertEqual(change(choice)[0],200)
                self.assertEqual(ai.effective_locale(),'es-PR')
                self.assertEqual(change(dict(choice,locale='en-US'))[0],400)
                self.assertEqual(ai.effective_locale(),'es-PR')

    def test_free_memory_and_reserved_storage_gate_model_downloads(self):
        with patch.object(worker,'reserve',return_value=8<<30), patch.object(assets,'files',return_value={
            'weights':('https://example.invalid',5<<30,'')}), patch.object(assets.shutil,'disk_usage',
            return_value=Mock(free=20<<30)) as disk:
            self.assertEqual([m['reason'] for m in assets.model_options()],['','memory'])
            disk.return_value.free = 6<<30
            self.assertEqual(assets.model_options()[0]['reason'],'storage')

    def test_launch_owner_outlives_request(self):
        C.set_setting('ai_enabled',1)
        running = threading.Event()
        launched = []
        proc = Mock()
        proc.stdout = io.BytesIO(b'')
        proc.wait.side_effect = lambda: running.wait(2)
        proc.poll.return_value = 0
        def start(*args, **kwargs):
            launched.append(threading.current_thread())
            return proc
        with patch.object(ai,'launch',side_effect=start):
            def launch():
                try:
                    self.service.start()
                finally:
                    C.close_db()
            request = threading.Thread(target=launch)
            request.start()
            request.join(2)
            self.assertFalse(request.is_alive())
            self.assertTrue(launched[0].is_alive())
            running.set()
            launched[0].join(2)
            self.assertEqual(self.service.progress['status'],'error')

    def test_reference_consent_encryption_and_forgetting(self):
        data = dict(action='enroll',name='Sample',image='unused')
        C.set_setting('ai_faces',1)
        with patch.object(ai,'enroll_image',return_value=[1.]+127*[0.]) as model:
            self.assertEqual(self.handler.local_ai(data)[1]['code'],'consent')
            model.assert_not_called()
            result = self.handler.local_ai({**data,'consent':True})[1]
            self.assertNotIn('vector',json.dumps(result))
            key = result['people'][0]['id']
            self.assertNotIn(b'Sample',(assets.root()/'people.bin').read_bytes())
            self.assertFalse(self.service.status(False)['people'])
            self.assertEqual(self.handler.local_ai({**data,'name':'Another','consent':True})[1]['code'],'duplicate')
        worker.Event(labels={'person'},votes=Counter({key:1})).store(self.event())
        self.assertFalse(self.events('match'))
        worker.Event(labels={'person','dog'},votes=Counter({key:2})).store(self.event(200))
        self.assertEqual(len(self.events('person')),2)
        self.assertEqual(self.events('match')[0]['ai']['people'],['Sample'])
        self.assertEqual(len(self.events('animal')),1)
        self.assertEqual(self.handler.local_ai(dict(action='forget',id=key))[0],200)
        self.assertEqual(ai.people(),{})
        self.assertFalse(self.events('match'))
        self.assertEqual(len(self.events()),2)
        self.db.execute('DELETE FROM events')
        self.assertEqual(self.db.execute('SELECT count(*) FROM event_ai').fetchone()[0],0)

    @patch.object(worker, 'sys', Mock(platform='simulated'))
    def test_single_event_two_distinct_frames_and_overload(self):
        detector = Mock()
        detector.sample.side_effect=[frame(car(x, label='bus'),car(121,label='person'),car(80,label='unknown'))
                                     for x in (16, 34)]
        detector.recognize.return_value=[{'id':'a'},{'id':'a'}]
        obj = worker.Analysis(detector)
        obj.since, obj.templates = 1, {'a':[1.]}
        path = Path(C.LIVE_DIR)/'live'/'cam'
        path.mkdir(parents=True)
        marker = path/'ai-motion'
        snapshot = path/'snapshot.jpg'
        marker.write_text('100')
        snapshot.write_bytes(b'frame1')
        with patch.object(worker.record_health,'read',return_value={'valid':True,'last_write_ms':C.now_ms()}) as health:
            self.assertEqual(obj.step(time.time()),'running')
            obj.step(time.time())
            self.assertEqual(obj.pending['cam',100].votes,{'a':1})
            snapshot.write_bytes(b'frame2')
            obj.step(time.time())
            pending = obj.pending['cam',100]
            self.event()
            marker.unlink()
            obj.step(time.time())
            self.assertEqual(pending.best, b'frame1')
            self.assertFalse(pending.best_has_vehicle)
            self.assertEqual(pending.subject['label'], 'person')
            self.assertEqual(self.events('vehicle')[0]['ai']['labels'],['bus','person'])
            self.assertEqual(len(self.events('match')),1)
            obj.jobs.append((time.time(),(1,'cam',100),[b'x']))
            obj.cpu = .95
            self.assertEqual(obj.step(time.time()),'paused')
            self.assertTrue(obj.throttle.is_set())
            self.assertFalse(obj.interrupt.is_set())
            self.assertTrue(obj.jobs)
            obj.cpu = 0
            health.return_value={'valid':True,'last_write_ms':C.now_ms()-7000}
            self.assertEqual(obj.step(time.time()),'paused')
            self.assertTrue(obj.throttle.is_set())
            self.assertFalse(obj.interrupt.is_set())
            self.assertTrue(obj.jobs)
            health.return_value={'valid':False}
            self.assertEqual(obj.step(time.time()),'paused')
            self.assertTrue(obj.throttle.is_set())
            self.assertFalse(obj.interrupt.is_set())
            self.assertTrue(obj.jobs)
            health.return_value={'valid':True,'last_write_ms':C.now_ms()}
            with patch.object(worker,'reserve',return_value=1024):
                self.assertEqual(obj.step(time.time()),'paused')
                self.assertTrue(obj.interrupt.is_set())
                self.assertFalse(obj.jobs)
            obj.step(time.time())
            self.assertFalse(obj.interrupt.is_set())
            self.assertEqual(detector.sample.call_count,2)

    def test_repeated_weak_person_needs_local_change(self):
        still = car(20, label='person', score=.51)
        second = car(22, label='person', score=.49)
        samples = [frame(still), frame(second, visible=[still, car(110)], base=90)]
        event = worker.Event(frames=[b'a', b'b'], samples=samples, votes=Counter({'a':2}))
        self.assertTrue(event.store(self.event()))
        self.assertFalse(event.labels)
        self.assertFalse(event.caption_frames(Mock()))
        self.assertFalse(self.events('person'))
        self.assertEqual(self.db.execute('SELECT matches FROM event_ai').fetchone()[0], '[]')
        self.assertEqual(samples[1][0], [second])

    def test_brief_person_wins_over_static_false_positive(self):
        still = car(20, label='person', score=.59)
        crossing = car(85, label='person', score=.44, width=8, height=20)
        samples = [frame(still), frame(still, crossing), frame(still)]
        event = worker.Event(frames=[b'a', b'b', b'c'], samples=samples)
        event.classify()
        self.assertEqual(event.labels, {'person'})
        self.assertEqual(event.best, b'b')
        self.assertEqual(event.subject, crossing)

    def test_confident_stationary_person_and_complete_caption_subject(self):
        edge = car(0, label='person', score=.87)
        complete = car(55, label='person', score=.81)
        event = worker.Event(frames=[b'a'], samples=[frame(edge)])
        event.classify()
        self.assertEqual(event.labels, {'person'})
        self.assertEqual(event.best, b'a')
        event.frames.extend([b'b', b'c'])
        event.samples.extend([frame(complete), frame(complete)])
        event.classify()
        self.assertEqual(event.best, b'b')
        self.assertEqual(event.subject, complete)

    def test_parked_car_is_not_an_event_label_or_caption_trigger(self):
        parked = car(13)
        event = worker.Event(frames=[b'a', b'b'], samples=[frame(parked), frame(parked)])
        self.assertTrue(event.store(self.event()))
        self.assertFalse(event.labels)
        self.assertFalse(event.caption_frames(Mock()))
        self.assertFalse(self.events('vehicle'))
        person = car(80, label='person')
        mixed = worker.Event(frames=[b'a', b'b'], samples=[frame(parked), frame(parked,person)])
        mixed.store(self.event(200))
        self.assertEqual(self.events('person')[0]['ai']['labels'], ['person'])
        self.assertFalse(self.events('vehicle'))
        detector = Mock()
        detector.subject_image.return_value = b'crop'
        self.assertEqual(mixed.caption_frames(detector), [b'crop'])
        detector.subject_image.assert_called_once_with(b'b', person['box'])
        self.assertFalse(mixed.best_has_vehicle)
        detector.subject_image.side_effect = ValueError('invalid')
        self.assertEqual(mixed.caption_frames(detector), [])

    def test_moving_car_after_initial_window_with_parked_truck(self):
        parked = car(12, label='truck', score=.97)
        detections = [frame(parked, car(x, y=8)) if x else frame(parked)
                      for x in [None]*13 + [65,76,87] + [None]*20]
        detector = Mock()
        detector.sample.side_effect = detections
        path = Path(C.LIVE_DIR)/'recent.jpg'
        event = worker.Event()
        now = time.time()
        for i in range(len(detections)):
            path.write_bytes(bytes([i]))
            os.utime(path, (now+i, now+i))
            self.assertEqual(event.sample(path, detector, {}, now+i), i < worker.MAX_SAMPLES)
            self.assertLessEqual(len(event.frames), worker.MAX_FRAMES)
            if i == 15:
                path.write_bytes(bytes([0]))
                os.utime(path, (now+i+.5, now+i+.5))
                self.assertFalse(event.sample(path, detector, {}, now+i+.5))
        self.assertEqual(detector.sample.call_count, 32)
        self.assertTrue(event.store(self.event()))
        self.assertEqual(self.events('vehicle')[0]['ai']['labels'], ['car'])
        self.assertTrue(event.best_has_vehicle)
        detector.subject_image.return_value = b'car'
        self.assertEqual(event.caption_frames(detector), [b'car'])
        detector.subject_image.assert_called_once_with(bytes([13]), car(65, y=8)['box'])

    def test_snapshot_before_motion_is_rejected(self):
        path = Path(C.LIVE_DIR)/'recent.jpg'
        path.write_bytes(b'earlier')
        detector = Mock()
        event = worker.Event(start_ms=path.stat().st_mtime_ns//1000000+100)
        self.assertFalse(event.sample(path, detector, {}, time.time()))
        detector.sample.assert_not_called()

    def test_caption_budget_stale_events_and_errors(self):
        obj = worker.Analysis(Mock(),'models','runner')
        key = self.event()
        worker.Event(labels={'car'}).store(key)
        obj.jobs.append((1,key,[b'x']))
        with patch.object(worker,'reserve',return_value=5<<30):
            obj.dispatch(5)
            self.assertIsNone(obj.task)
        obj.dispatch(1 + worker.MAX_WAIT + 1)
        self.assertFalse(obj.jobs)
        with patch('nvr.ai_gemma.describe',side_effect=RuntimeError()):
            task = threading.Thread(target=obj.caption,args=(key,[b"x"]))
            task.start()
            task.join(2)
        self.assertTrue(obj.caption_error)
        self.assertEqual(len(self.events('vehicle')),1)
        self.db.execute('DELETE FROM events')
        self.assertEqual(self.event(500)[0],key[0])
        worker.Event(labels={'bus'}).store((key[0],'cam',500))
        with patch('nvr.ai_gemma.describe',return_value='old'):
            task = threading.Thread(target=obj.caption,args=(key,[b"x"]))
            task.start()
            task.join(2)
        self.assertFalse(self.events('described'))

    def test_distinct_snapshots_can_share_a_timestamp_but_never_a_vote(self):
        event = worker.Event()
        detector = Mock()
        detector.sample.return_value = frame()
        path = Path(C.LIVE_DIR)/'shared.jpg'
        stamp = int(time.time()) * 1_000_000_000
        for data, delta, accepted in ((b'first', 0, True), (b'first', 0, False),
                                      (b'other', 0, True), (b'older', -1_000_000_000, False),
                                      (b'first', 0, False), (b'other', 1_000_000_000, False)):
            path.write_bytes(data)
            os.utime(path, ns=(stamp, stamp+delta))
            self.assertEqual(event.sample(path, detector, {}, stamp/1e9), accepted)
        self.assertEqual(detector.sample.call_count, 2)
        self.assertEqual(event.frames, [b'first', b'other'])
        self.assertEqual(event.times, [stamp//1_000_000]*2)

    def test_verified_vision_archive_is_the_one_unpacked(self):
        make_zip = zipfile.ZipFile
        def archive(value):
            buf = io.BytesIO()
            with make_zip(buf, 'w') as wheel:
                wheel.writestr('sample.txt', value)
            return buf.getvalue()

        root = Path(C.DATA_DIR)
        package = root/'opencv.whl'
        dest = root/'unpacked'
        good, other = archive(b'first'), archive(b'other')
        package.write_bytes(good)
        manifest = {package.name: ('', len(good), hashlib.sha256(good).hexdigest())}

        def replaced(source):
            package.write_bytes(other)
            return make_zip(source)

        with (patch.object(assets, 'files', return_value=manifest),
              patch.object(assets, 'root', return_value=root),
              patch.object(assets.native, 'BUNDLED', False),
              patch.object(assets.sys, 'path', list(assets.sys.path)),
              patch.object(assets.zipfile, 'ZipFile', side_effect=replaced)):
            assets.prepare('vision', dest)
            self.assertEqual((dest/'sample.txt').read_bytes(), b'first')
            with self.assertRaises(ValueError):
                assets.prepare('vision', root/'untrusted')
            self.assertFalse((root/'untrusted').exists())

    def test_full_asset_check_reads_contents_even_when_metadata_repeats(self):
        path = Path(C.DATA_DIR)/'model.data'
        data = b'abc'
        spec = ('', len(data), hashlib.sha256(data).hexdigest())
        path.write_bytes(data)
        info = path.lstat()
        with patch.object(Path, 'lstat', return_value=info):
            self.assertTrue(assets.valid(path, spec, full=True))
            path.write_bytes(b'def')
            self.assertTrue(assets.valid(path, spec, full=False))
            self.assertFalse(assets.valid(path, spec, full=True))
            path.write_bytes(data)
            self.assertTrue(assets.valid(path, spec, full=True))

    def test_only_pinned_downloads(self):
        d = Path(C.DATA_DIR)
        data = gzip.compress(b'test')
        spec = ('https://github.com/sample',len(data),hashlib.sha256(data).hexdigest())
        file = d/'runtime.gz'
        file.write_bytes(data)
        self.assertTrue(assets.valid(file,spec,full=True))
        file.write_bytes(b'X'*len(data))
        self.assertFalse(assets.valid(file,spec,full=True))
        with self.assertRaises(ValueError):
            assets.fetch(file,('http://github.com/file',*spec[1:]))
        for url in ('https://else.invalid','http://github.com/file','https://github.com.else.invalid'):
            with self.assertRaises(ValueError):
                assets._Redirect().redirect_request(None,None,302,'',{},url)
        with patch.object(assets,'files',return_value={'runtime.gz':spec}),patch.object(assets,'root',return_value=d):
            with tempfile.TemporaryDirectory() as work:
                with self.assertRaises(ValueError):
                    assets.prepare('gemma',work)
                file.write_bytes(data)
                with self.assertRaisesRegex(ValueError,'invalid binary'):
                    assets.prepare('gemma',work)
                self.assertFalse((Path(work)/'llama-mtmd-cli').stat().st_mode & 0o111)
