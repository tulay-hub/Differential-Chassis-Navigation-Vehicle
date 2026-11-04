#!/usr/bin/env python3
"""Normalize VNC CUT_BUFFER0 into a GTK clipboard with standard TARGETS.
Text stays in memory; it is never logged, saved, or executed.
"""
import ctypes
import os
import fcntl
from pathlib import Path
import gi
gi.require_version('Gtk','3.0')
from gi.repository import Gtk,Gdk,GLib
cache=Path.home()/'.cache/norco_car';cache.mkdir(parents=True,exist_ok=True)
lock=open(cache/'vnc_clipboard_bridge.lock','w')
try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:raise SystemExit(0)
x=ctypes.CDLL('libX11.so.6');P=ctypes.c_void_p;U=ctypes.c_ulong;I=ctypes.c_int
x.XOpenDisplay.argtypes=[ctypes.c_char_p];x.XOpenDisplay.restype=P
x.XDefaultRootWindow.argtypes=[P];x.XDefaultRootWindow.restype=U
x.XInternAtom.argtypes=[P,ctypes.c_char_p,I];x.XInternAtom.restype=U
x.XGetWindowProperty.argtypes=[P,U,U,ctypes.c_long,ctypes.c_long,I,U,ctypes.POINTER(U),ctypes.POINTER(I),ctypes.POINTER(U),ctypes.POINTER(U),ctypes.POINTER(P)]
x.XFree.argtypes=[P]
d=x.XOpenDisplay(None)
if not d:raise RuntimeError('X display unavailable')
root=x.XDefaultRootWindow(d);atom=x.XInternAtom(d,b'CUT_BUFFER0',0)
clipboard=Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD);last=None

def poll():
 global last
 actual=U();fmt=I();count=U();remaining=U();data=P()
 rc=x.XGetWindowProperty(d,root,atom,0,262144,0,0,ctypes.byref(actual),ctypes.byref(fmt),ctypes.byref(count),ctypes.byref(remaining),ctypes.byref(data))
 try:
  if rc or fmt.value!=8 or not data or remaining.value:return True
  raw=ctypes.string_at(data,count.value)
  if raw==last:return True
  last=raw
  if not raw:return True
  try:text=raw.decode('utf-8')
  except UnicodeDecodeError:text=raw.decode('latin1')
  clipboard.set_text(text,-1)
 finally:
  if data:x.XFree(data)
 return True
GLib.timeout_add(300,poll);poll();Gtk.main()
