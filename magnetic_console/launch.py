"""Windowed launcher with persistent startup/crash diagnostics."""
from pathlib import Path
import sys
import traceback
import datetime

root=Path(__file__).resolve().parent
logs=root/'artifacts'; logs.mkdir(exist_ok=True)
stream=(logs/'application.log').open('a',encoding='utf-8',buffering=1)
sys.stdout=stream; sys.stderr=stream
print('\nSTART',datetime.datetime.now().isoformat())
def exception_hook(kind,value,tb):
    traceback.print_exception(kind,value,tb,file=stream)
sys.excepthook=exception_hook
try:
    from app import main
    main()
except Exception as exc:
    traceback.print_exc(file=stream)
    from tkinter import Tk, messagebox
    root_window=Tk(); root_window.withdraw()
    messagebox.showerror('磁场扫描控制台启动失败',str(exc)+'\n\n日志：'+str(logs/'application.log'))
    root_window.destroy()
