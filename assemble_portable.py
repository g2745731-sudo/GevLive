"""Assemble a transferable Windows x64 one-folder release from the local PyInstaller build."""
from pathlib import Path
import sys,shutil,subprocess,importlib.metadata as md,hashlib
from runtime_paths import ROOT
from capture import find_ffmpeg

def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(4*1024*1024),b''):h.update(chunk)
    return h.hexdigest()
def copy_license(src,dst):
    if src.is_file():shutil.copy2(src,dst)
def assemble():
    root=ROOT;source=root/'_dist_final'/'GevLive';dest=root/'Portable'
    if dest.exists():raise RuntimeError('Portable already exists; refusing to overwrite.')
    if not (source/'GevLive.exe').is_file() or not (source/'_internal'/'python312.dll').is_file():
        raise RuntimeError('Build is incomplete.')
    # Original installed Gyan static x64 binary; never substitute a random FFmpeg from a URL.
    f=Path(find_ffmpeg()).resolve()
    package=f.parent.parent
    if not (package/'LICENSE').is_file() or not (package/'README.txt').is_file():
        raise RuntimeError('Expected FFmpeg license and upstream README were not found.')
    build=subprocess.check_output([str(f),'-version'],stderr=subprocess.STDOUT,timeout=15).decode('utf-8',errors='replace')
    if 'www.gyan.dev' not in build or '9.1-full_build' not in build:raise RuntimeError('Unexpected FFmpeg build.')
    shutil.copytree(source,dest)
    ff=dest/'ffmpeg';ff.mkdir()
    shutil.copy2(f,ff/'ffmpeg.exe')
    shutil.copy2(package/'LICENSE',ff/'LICENSE')
    shutil.copy2(package/'README.txt',ff/'UPSTREAM_README.txt')
    (ff/'BUILD.txt').write_text(build+'\nSHA-256: '+digest(ff/'ffmpeg.exe')+'\n',encoding='utf-8')
    (ff/'SOURCE.txt').write_text(
        'Original Gyan Windows x64 static FFmpeg 9.1 full build, separate executable.\n'
        'Binary distribution / source information: https://www.gyan.dev/ffmpeg/builds/\n'
        'Exact FFmpeg commit in upstream README: https://github.com/FFmpeg/FFmpeg/commit/74e4393595\n'
        'See LICENSE (GPL v3) and UPSTREAM_README.txt for upstream configuration and source references.\n'
        'Redistributors of this binary must also meet GPLv3 corresponding-source obligations. '
        'This folder holds the unmodified executable and upstream source references, not an independent complete source archive of all linked upstream libraries.\n',encoding='utf-8')
    licenses=dest/'ThirdPartyLicenses';licenses.mkdir()
    py=Path(sys.executable).parent
    copy_license(py/'LICENSE.txt',licenses/'Python-LICENSE.txt')
    copy_license(py/'tcl'/'tk8.6'/'license.terms',licenses/'Tk-license.terms')
    pil=md.distribution('Pillow')
    for p in pil.files or []:
        if ('licenses' in p.parts or p.name.upper().startswith('LICENSE')) and pil.locate_file(p).is_file():
            shutil.copy2(pil.locate_file(p),licenses/('Pillow-'+p.name))
    for d in (root/'_build_tools').glob('*.dist-info'):
        lic=d/'licenses'
        if lic.is_dir():
            for p in lic.rglob('*'):
                if p.is_file():shutil.copy2(p,licenses/(d.name.replace('.dist-info','')+'-'+p.name))
    # Protocol docs supplied for direct portable binary usage.
    for p in (root/'portable_docs').glob('*.md'):shutil.copy2(p,dest/p.name)
    readme=(root/'README.md').read_text(encoding='utf-8')
    readme=readme.replace('**Открыть: GevLive.cmd на рабочем столе в папке GevLive.**','**Открыть: GevLive.exe двойным кликом.**')
    readme=readme.replace('python setup_local_vision.py --confirm-download','GevLive.exe --install-local-vision --confirm-download')
    readme=readme.replace('GevLive.cmd --self-test','GevLive.exe --self-test').replace('python -B model_adapter.py --self-test','GevLive.exe --model-self-test')
    old='Windows 10/11, 64-разрядный Python 3.10+ с tkinter и Pillow (версия с Image.Resampling); FFmpeg с gfxcapture для окна и testsrc2 для демо. Путь берётся из PATH или из приложения WinGet Gyan.FFmpeg. Пакетов при запуске программа не устанавливает. В папке также есть capture_reqs.txt с техническим описанием.'
    readme=readme.replace(old,'Windows 10/11 x64. Python 3.12, tkinter, Pillow и FFmpeg уже находятся в переносимой папке. Захват требует штатную поддержку Windows Graphics Capture. Пакеты не устанавливаются при запуске, прав администратора не требуется.')
    transfer='''## Перенос на другой Windows-компьютер
Копируйте папку Portable **целиком**, в том числе _internal и ffmpeg, затем запускайте GevLive.exe. Не требуется установка Python, Pillow, FFmpeg или регистрация MCP. Отдельные команды для вашего ИИ-клиента (смотрите MCP.md): GevLive.exe --cli map и GevLive.exe --mcp. Клиенту нужно дать путь к этому EXE на его компьютере; он не получит автоматического доступа к экрану или кликам. Запуск GUI всегда вручную, захват и MCP включаются владельцем. Config других приложений не меняется.

Локальная модель Qwen опциональна. Копировать или удалять **только** Qwen3-VL-local.json, Qwen3-VL-cli-only.json и каталог local_vision можно для уменьшения размера комплекта. GUI, preview, UIA-карта, MCP/CLI работают без неё. Если веса отсутствуют, отдельная команда установки выше скачивает их только после явного --confirm-download. Не копируйте токены или учётные данные: они не требуются и отсутствуют в пакете.

FFmpeg поставляется как неизменённый отдельный исполняемый файл, лицензия GPLv3 и данные оригинальной сборки в папке ffmpeg. При дальнейшем распространении FFmpeg соблюдайте условия лицензии, в том числе предоставление соответствующих исходников; ссылки на оригинального поставщика и точный commit указаны в SOURCE.txt.

'''
    readme=readme.replace('### Первые 30 секунд',transfer+'### Первые 30 секунд',1)
    (dest/'README.md').write_text(readme,encoding='utf-8')
    print('Portable assembled:',dest)
    print('Size without optional weights:',sum(p.stat().st_size for p in dest.rglob('*') if p.is_file()))
if __name__=='__main__':assemble()
