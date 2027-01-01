"""Single Windows x64 entrypoint. GUI by default, console retained for CLI/MCP/testing."""
from __future__ import annotations
import ctypes
from ctypes import wintypes
import sys

def _hide_owned_console():
    # When launched from Explorer this app owns a temporary console. Never hide
    # a shared terminal belonging to the caller.
    try:
        kernel=ctypes.windll.kernel32
        ids=(wintypes.DWORD*8)()
        kernel.GetConsoleWindow.restype=wintypes.HWND
        hwnd=kernel.GetConsoleWindow()
        if hwnd and kernel.GetConsoleProcessList(ids,len(ids))==1:
            ctypes.windll.user32.ShowWindow(hwnd,0)
    except Exception:pass

def main():
    if len(sys.argv)>1:
        mode=sys.argv[1]
        if mode=='--cli':
            del sys.argv[1]
            from gevlive_cli import main as cli
            return cli()
        if mode=='--mcp':
            from gevlive_mcp import serve
            try:serve(sys.stdin.buffer,sys.stdout.buffer)
            except (BrokenPipeError,KeyboardInterrupt):pass
            return 0
        if mode=='--self-test':
            import qa_selftest
            return qa_selftest.run()
        if mode=='--model-self-test':
            import model_adapter
            return model_adapter._selftest()
        if mode=='--version':
            print('GevLive portable Windows x64 / 1.0')
            return 0
        if mode=='--install-local-vision' and sys.argv[2:]==['--confirm-download']:
            # Explicit user-requested install only. No model bundled or automatic network action.
            from setup_local_vision import run
            run('all');return 0
        if mode in ('--help','-h'):
            print('GevLive.exe [--cli ... | --mcp | --self-test | --version | --install-local-vision --confirm-download]')
            return 0
        print('Unknown argument. Use --help.',file=sys.stderr);return 2
    _hide_owned_console()
    import actions as act
    import tkinter as tk
    from app import GevLive
    act.dpi_aware()
    root=tk.Tk();ui=GevLive(root);root.mainloop()
    return 0

if __name__=='__main__':raise SystemExit(main())
