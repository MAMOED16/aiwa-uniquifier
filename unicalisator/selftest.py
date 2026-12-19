"""Optional offline test for the installed bundle. No user files or preferences changed."""
import subprocess
import tempfile
from pathlib import Path
from .core import binary,run_batch,PROCESS_FLAGS
from .preview import first_frame


def smoke(app,window):
    with tempfile.TemporaryDirectory(prefix='studio-smoke-') as tmp:
        root=Path(tmp)
        paths=[root/f'Clip {n}.mp4' for n in range(3)]
        subprocess.run([binary('ffmpeg'),'-v','error','-f','lavfi','-i','testsrc2=s=480x600:r=30:d=2',
                        '-f','lavfi','-i','sine=d=2','-c:v','libx264','-c:a','aac',str(paths[0])],
                       check=True,creationflags=PROCESS_FLAGS)
        for target in paths[1:]: target.write_bytes(paths[0].read_bytes())
        long_name=root/('Long source name '*6+'.mp4')
        long_name.touch()
        window.add_paths([paths[0],long_name,paths[1]])
        window.files.setCurrentRow(2)
        app.processEvents()
        files=window.files
        assert files.horizontalScrollBar().maximum()==0
        remove=files.itemWidget(files.item(1))
        assert files.viewport().rect().contains(remove.geometry())
        assert not remove.icon().pixmap(17,17).isNull()
        window.set_editable(False)
        assert not remove.isEnabled()
        window.set_editable(True)
        remove.click()
        assert window.paths()==[p.resolve() for p in paths[:2]]
        assert files.currentRow()==1 and long_name.exists()
        window.clear.click()
        assert not files.count() and not window.start.isEnabled()
        window.add_paths(paths)
        window.dmin.setValue(6)
        window.dmax.setValue(6)
        window.fps.setValue(90)
        assert window.sample.currentData() is None
        window.grade['contrast'].setValues(3, 7)
        # Editing a handle switches to that endpoint until Variant 1 is selected.
        endpoint=window.sample.currentData()
        assert endpoint in (0,1)
        assert window.preview_settings().contrast == (3,7)[endpoint]
        window.sample.setCurrentText('Вариант 1')
        window.blur_on.setChecked(True)
        window.overlay.edit.setText(str(root/'layer.png'))
        subprocess.run([binary('ffmpeg'),'-v','error','-f','lavfi','-i','color=red:s=160x100',
                        '-frames:v','1',str(root/'layer.png')],check=True,creationflags=PROCESS_FLAGS)
        window.opacity.setValue(30)
        window.size_mb.setValue(10)
        assert window.settings().mode=='fast' and window.settings().compact_tail
        assert window.workers.text()=='Все' and not window.settings().speech_mono
        window.speech_mono.setCurrentIndex(1)
        cfg=window.settings()
        assert cfg.target_mb==10 and cfg.speech_mono and cfg.workers==0
        bar=window.presets
        bar.store('smoke','Тест',bar.snapshot())
        window.fps.setValue(50)
        bar.revert_action.trigger()
        assert not bar.dirty and window.settings()==cfg
        from PySide6.QtCore import QSettings
        reopened=type(window)(QSettings(window.prefs.fileName(),QSettings.IniFormat))
        assert reopened.presets.active=='smoke'
        assert reopened.presets.snapshot()==bar.snapshot()
        assert not reopened.paths()
        reopened.close()
        from .core import color_values,source_seed
        from dataclasses import replace
        window.files.setCurrentRow(1)
        assert color_values(window.preview_settings(),1)==color_values(replace(cfg,seed=source_seed(cfg.seed,1)),1)
        data,_=first_frame(paths[0],cfg)
        assert data.startswith(b'\x89PNG')
        app.processEvents()
        result=run_batch(paths,root/'out',cfg)
        assert not result['failed'],result['failed']
        assert len(result['completed'])==3
        assert all(p.suffix=='.mp4' for p in (root/'out').rglob('*') if p.is_file())
        if result['encoder'] in ('hevc_videotoolbox','hevc_nvenc'):
            window.mode.setCurrentIndex(1)
            test=replace(window.settings(),duration_min=18,duration_max=18,music=str(paths[0]))
            quality=run_batch(paths[0],root/'quality',test)
            assert not quality['failed'],quality['failed']
            report=quality['reports'][quality['completed'][0]]
            assert all(r['rate_control']['quality'] is not None for r in result['reports'].values())
            assert report['encoder']=='libx265' and report['rate_control']['passes']==2
            assert any(t['stage']=='x265_analysis' for t in report['stage_timings'])
            assert report['rate_control']['compact'],report['rate_control']
        window.close()
        return 0
