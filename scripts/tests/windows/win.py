import sys, gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib
GLib.set_prgname(sys.argv[2] if len(sys.argv) > 2 else "testwin")
w = Gtk.Window(title=sys.argv[1]); w.connect("destroy", Gtk.main_quit); w.add(Gtk.Label(label=sys.argv[1])); w.show_all(); Gtk.main()
