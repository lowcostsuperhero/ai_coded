#!/usr/bin/python
# name: $Id: flightwall.py 2.main-2 15:31:11 29-Nov-2026 claude-opus-5-5 $
# use: Python re-implementation of TheFlightWall_OSS firmware
#      (github.com/AxisNimble/TheFlightWall_OSS) that draws an LED panel
#      in a terminal window instead of on WS2812B panels; no browser, no
#      extra packages
# usage: python flightwall.py -h
# imp: data flow is the firmware's: state vectors (OpenSky) -> flight
#      info (AeroAPI) -> display names (TheFlightWall CDN) -> card cycled
#      on the panel. Without OpenSky/AeroAPI credentials the free
#      airplanes.live and adsbdb.com services stand in for them.
#      Beyond the firmware (layout = wall, a 128x72 panel): airline logo,
#      progress bar with takeoff/landing times, ADS-B readings (altitude,
#      speed, track, vertical rate) and what the plane is doing.
#      The 5x7 font is Adafruit GFX's classic glcdfont (BSD licence,
#      Copyright (c) 2012 Adafruit Industries), the font the firmware's
#      panel uses.

import os
import re
import shutil
import sys
import threading
import time
                               # everything shared with flightmap.py:
                               # settings, fetchers, the panel's layouts
from flightdata import *

###########################################################################
###
### s i x e l
###
###########################################################################

def sixel_encode(pixels, top_pad = 0):
   """
      use:  turns rows of (r, g, b) / None into a Sixel image; None
            pixels are transparent so the panel shows through
      usage: top_pad = transparent rows added on top (used to start the
            picture half a character cell down)
      imp:  up to 255 colours: the colours are reduced to 5, 4 or 3 bits
            per channel until they fit
   """
   rows   = [[None] * len(pixels[0])] * top_pad + pixels
   height = len(rows)
   width  = len(rows[0])
   for bits in (5, 4, 3, 2):
      shift = 8 - bits
      seen  = {}
      for row in rows:
         for c in row:
            if (c is not None):
               key = (c[0] >> shift, c[1] >> shift, c[2] >> shift)
               seen[key] = seen.get(key, 0) + 1
      if (len(seen) <= 255):
         break
   index = {key: i + 1 for i, key in enumerate(seen)}
   half  = (1 << shift) >> 1
   out   = ["\x1bP0;1;0q", f'"1;1;{width};{height}']
   for key, i in index.items():
      rgb = [min(255, (v << shift) + half) if (shift) else v for v in key]
      out.append("#%d;2;%d;%d;%d" % ((i,) + tuple(v * 100 // 255
                                                   for v in rgb)))
   for band in range(0, height, 6):
      used = {}
      for dy in range(6):
         if (band + dy >= height):
            break
         for x, c in enumerate(rows[band + dy]):
            if (c is not None):
               key  = (c[0] >> shift, c[1] >> shift, c[2] >> shift)
               cols = used.setdefault(index[key], [0] * width)
               cols[x] |= 1 << dy
      parts = []
      for i, cols in used.items():
         line = ["#%d" % i]
         x    = 0
                               # run-length: !count char for repeats
         while (x < width):
            run = 1
            while ((x + run < width) and (cols[x + run] == cols[x])):
               run += 1
            ch = chr(63 + cols[x])
            line.append(f"!{run}{ch}" if (run > 3) else ch * run)
            x += run
         parts.append("".join(line))
      out.append("$".join(parts) + "-")
   out.append("\x1b\\")
   return("".join(out))

###########################################################################

def query_terminal(request, timeout = 0.6):
   """
      use:  sends a query sequence and collects the terminal's answer
      post: returns what came back (may be "" if nothing did)
      imp:  needs a real console on stdin; Windows wants virtual
            terminal input switched on to pass the answer through
   """
   if (not (sys.stdin.isatty() and sys.stdout.isatty())):
      return("")
   answer = ""
   if (os.name == "nt"):
      import ctypes
      import msvcrt
      kernel32 = ctypes.windll.kernel32
      handle   = kernel32.GetStdHandle(-10)
      mode     = ctypes.c_uint32()
      if (not kernel32.GetConsoleMode(handle, ctypes.byref(mode))):
         return("")
                               # virtual terminal input on; line input,
                               # echo and processed input off
      kernel32.SetConsoleMode(handle, (mode.value | 0x0200) & ~0x0007)
      try:
         sys.stdout.write(request)
         sys.stdout.flush()
         end = time.time() + timeout
         while (time.time() < end):
            if (msvcrt.kbhit()):
               answer += msvcrt.getwch()
               end     = max(end, time.time() + 0.05)
            else:
               time.sleep(0.01)
      finally:
         kernel32.SetConsoleMode(handle, mode.value)
      return(answer)
   import select
   import termios
   import tty
   fd  = sys.stdin.fileno()
   old = termios.tcgetattr(fd)
   try:
      tty.setcbreak(fd)
      sys.stdout.write(request)
      sys.stdout.flush()
      end = time.time() + timeout
      while (time.time() < end):
         ready, _, _ = select.select([fd], [], [], 0.05)
         if (ready):
            answer += os.read(fd, 256).decode("latin-1")
            end     = max(end, time.time() + 0.05)
   finally:
      termios.tcsetattr(fd, termios.TCSADRAIN, old)
   return(answer)

###########################################################################

def sixel_support():
   """
      post: returns (supported, (cell width, cell height) in pixels)
      imp:  the Device Attributes answer lists 4 when Sixel works; the
            cell size comes from CSI 16 t (Windows Terminal answers with
            its fixed 10x20 Sixel cell), else 10x20 is assumed
   """
   answer = query_terminal("\x1b[c")
   match  = re.search(r"\x1b\[\?([0-9;]*)c", answer)
   if ((not match) or ("4" not in match.group(1).split(";"))):
      return(False, (10, 20))
   answer = query_terminal("\x1b[16t")
   match  = re.search(r"\x1b\[6;(\d+);(\d+)t", answer)
   if (match and int(match.group(1)) and int(match.group(2))):
      return(True, (int(match.group(2)), int(match.group(1))))
   return(True, (10, 20))

###########################################################################
###
### t e r m i n a l
###
###########################################################################

def enable_ansi():
   """
      use:  lets cmd.exe/conhost understand ANSI colour codes
      post: returns False when the console refuses (very old Windows)
      imp:  Windows 10 1511+ supports them once
            ENABLE_VIRTUAL_TERMINAL_PROCESSING (0x0004) is set
   """
   try:
      sys.stdout.reconfigure(encoding = "utf-8")
   except (AttributeError, ValueError):
      pass
   if (os.name != "nt"):
      return(True)
   import ctypes
   kernel32 = ctypes.windll.kernel32
   handle   = kernel32.GetStdHandle(-11)
   mode     = ctypes.c_uint32()
   if (not kernel32.GetConsoleMode(handle, ctypes.byref(mode))):
      return(False)
   return(bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004)))

###########################################################################

class TerminalRenderer:
   """
      name: TerminalRenderer
      use:  paints the matrix with "upper half block" characters: one
            terminal cell = two vertically stacked LEDs, so a 128x72
            panel needs 128 columns by 36 rows (plus a status line)
   """
   OFF = (22, 22, 22)

   def __init__(self, brightness, sixel = False, cell = (10, 20)):
      self.scale  = max(0, min(255, brightness)) / 255.0
      self.last   = None
      self.sixel  = sixel
      self.cell   = cell
      self.images = {}

   ########################################################################

   def start(self):
                               # alternate screen, hide cursor, clear
      sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J")
      sys.stdout.flush()

   ########################################################################

   def stop(self):
      sys.stdout.write("\x1b[0m\x1b[?25h\x1b[?1049l")
      sys.stdout.flush()

   ########################################################################

   @staticmethod
   def wait(seconds):
      time.sleep(seconds)

   ########################################################################

   def _rgb(self, color):
      if (color is None):
         return(self.OFF)
      return(tuple(max(self.OFF[i], int(color[i] * self.scale))
                   for i in range(3)))

   ########################################################################

   def draw(self, matrix, status, overlay = None):
      """
         use:  paints the panel pixel for pixel, centred in the terminal
         imp:  never scaled, since a bitmap font can't be resized and
               stay crisp: a window smaller than the panel shows its top
               left part, cutting off the right and/or bottom edge; a
               larger one centres it at full size
      """
      size = shutil.get_terminal_size((80, 24))
      key  = (matrix.key(), status, size,
              overlay["key"] if (overlay) else None)
      if (key == self.last):
         return
      self.last = key
      rows      = (matrix.height + 1) // 2
                               # one row below the panel for the status
                               # line, when there is room for it
      left  = max(0, (size.columns - matrix.width) // 2)
      top   = max(0, (size.lines - rows - 1) // 2)
      shown = min(rows, size.lines)
      cols  = min(matrix.width, size.columns)
      out   = ["\x1b[0m\x1b[2J"]
      for r in range(shown):
         out.append(f"\x1b[{top + r + 1};{left + 1}H")
         upper = matrix.pixels[2 * r]
         lower = (     matrix.pixels[2 * r + 1]
                  if (2 * r + 1 < matrix.height)
                  else [None] * matrix.width)
         prev  = None
         for x in range(cols):
            fg = self._rgb(upper[x])
            bg = (     (0, 0, 0) if (2 * r + 1 >= matrix.height)
                  else self._rgb(lower[x]))
            if ((fg, bg) != prev):
               out.append("\x1b[38;2;%d;%d;%dm\x1b[48;2;%d;%d;%dm"
                          % (fg + bg))
               prev = (fg, bg)
            out.append("▀")
         out.append("\x1b[0m")
      if (top + rows < size.lines):
         out.append(f"\x1b[{top + rows + 1};{left + 1}H\x1b[0m\x1b[2m"
                    + status[:cols] + "\x1b[0m")
      if (overlay and self.sixel):
         out.append(self._picture(overlay, left, top, size))
      sys.stdout.write("".join(out))
      sys.stdout.flush()

   ########################################################################

   def _picture(self, overlay, left, top, size):
      """
         use:  the logo as a Sixel picture over its patch of the panel
         post: returns the escape sequence, or "" when the patch is not
               wholly in the window (a cut-off picture would scroll)
         imp:  one LED is one cell wide and half a cell high, so the
               patch is size cells wide and size / 2 cells high; a patch
               starting on an odd LED row starts half a cell down
      """
      cw, ch = self.cell
      x      = overlay["x"]
      y      = overlay["y"]
      n      = overlay["size"]
      col    = left + x
      row    = top + y // 2
      if ((col + n > size.columns) or
          (top + (y + n + 1) // 2 >= size.lines)):
         return("")
      key = (overlay["key"], cw, ch, self.scale)
      if (key not in self.images):
         w, h, rgba = overlay["image"]
         box_w      = n * cw
         box_h      = n * ch // 2
         pixels     = scale_image(w, h, rgba, box_w, box_h, self.scale)
         self.images[key] = sixel_encode(pixels, (y % 2) * ch // 2)
      return(f"\x1b[{row + 1};{col + 1}H" + self.images[key])

###########################################################################

class WindowClosed(Exception):
   """
      name: WindowClosed
      use:  raised when the GUI window is closed, to stop like Ctrl+C
   """

###########################################################################

class GuiRenderer:
   """
      name: GuiRenderer
      use:  shows the panel in a window drawn as an LED board: square
            LEDs in a tight grid, thin dark gaps between them, unlit
            ones dimly visible; the window can be resized and the LEDs
            grow or shrink with it (they stay square and sharp)
      imp:  tkinter, which comes with Python; a canvas holds one item
            per LED, and only the LEDs that change are recoloured. The
            Flight(s) box at the top works like stock_tracker's
            Ticker(s) box: Enter or leaving the box applies it, and a
            flight deleted from it goes once typing pauses
   """
   BOARD = (10, 10, 12)
   OFF   = (34, 34, 38)
                               # gap between LEDs as a fraction of their
                               # spacing (at least one screen pixel)
   GAP   = 1.0 / 6.0

   def __init__(self, brightness, on_map = None, on_follow = None,
                follow = ()):
      import tkinter
      self.tk        = tkinter
                               # the Map button's action (flightmap)
      self.on_map    = on_map
                               # called with the Flight(s) box's list
      self.on_follow = on_follow
      self.follow    = list(follow)
      self.entry     = None
      self.text      = None
      self.typing    = None
      self.scale   = max(0, min(255, brightness)) / 255.0
      self.root    = None
      self.canvas  = None
      self.label   = None
      self.size    = None
      self.leds    = []
      self.shown   = []
      self.closed  = False
      self.resized = False
      self.status  = None

   ########################################################################

   def start(self):
      tk        = self.tk
      board     = self.hex(self.BOARD)
      self.root = tk.Tk()
      self.root.title("FlightWall")
      self.root.configure(background = board)
      self.root.protocol("WM_DELETE_WINDOW", self._close)
      if (self.on_follow):
         self._top_bar(board)
                               # status line and Map button at the
                               # bottom, packed first so a small window
                               # keeps them
      bar = tk.Frame(self.root, background = board)
      bar.pack(side = "bottom", fill = "x")
      if (self.on_map):
         tk.Button(bar, text = "Map", command = self.on_map,
                   background = "#2a2a30", foreground = "#d0d0d8",
                   activebackground = "#3a3a42",
                   activeforeground = "#ffffff", relief = "flat",
                   padx = 10, pady = 0, borderwidth = 0,
                   font = "TkDefaultFont").pack(side = "right", padx = 4,
                                                pady = 2)
      self.label = tk.Label(bar, background = board,
                            foreground = "#808080", anchor = "w",
                            font = "TkFixedFont")
      self.label.pack(side = "left", fill = "x", expand = True)
      self.canvas = tk.Canvas(self.root, background = board,
                              highlightthickness = 0)
      self.canvas.pack(fill = "both", expand = True)
      self.canvas.bind("<Configure>", self._configure)
                               # a click on the panel leaves the box
                               # (which applies it)
      self.canvas.bind("<Button-1>", lambda e: self.root.focus_set())

   ########################################################################

   def _top_bar(self, board):
      """
         use:  the strip at the top: the Flight(s) box
      """
      tk  = self.tk
      bar = tk.Frame(self.root, background = board)
      bar.pack(side = "top", fill = "x", pady = (4, 0))
      tk.Label(bar, text = "Flight(s):", background = board,
               foreground = "#d0d0d8",
               font = "TkDefaultFont").pack(side = "left", padx = (6, 4))
      self.text  = tk.StringVar(value = " ".join(self.follow))
      self.entry = tk.Entry(bar, textvariable = self.text, width = 40,
                            background = "#2a2a30",
                            foreground = "#ffffff",
                            insertbackground = "#ffffff",
                            relief = "flat", font = "TkDefaultFont")
      self.entry.pack(side = "left", pady = 2, ipady = 2)
      tk.Label(bar, text = f"up to {MAX_FOLLOW}; Enter to follow",
               background = board, foreground = "#808080",
               font = "TkDefaultFont").pack(side = "left", padx = 6)
      self.entry.bind("<Return>", lambda e: self._apply())
      self.entry.bind("<FocusOut>", lambda e: self._apply())
      self.entry.bind("<KeyRelease>", self._typed)
      self.entry.bind("<Escape>", lambda e: (
                                     self.text.set(" ".join(self.follow)),
                                     self.root.focus_set()))

   ########################################################################

   def _apply(self, removed_only = False):
      """
         use:  makes the Flight(s) box the list of flights followed
         usage: removed_only: only when flights were deleted from it
               (typing paused), not added
      """
      self.typing = None
      want        = follow_list(self.text.get())
      if (want == self.follow):
         return
      if (removed_only and any((w not in self.follow) for w in want)):
         return
      self.follow = want[:MAX_FOLLOW]
      if (len(want) > MAX_FOLLOW):
         self.text.set(" ".join(self.follow))
      self.on_follow(self.follow)

   ########################################################################

   def _typed(self, event):
      if (event.keysym in ("Return", "Escape")):
         return
      if (self.typing):
         self.root.after_cancel(self.typing)
      self.typing = self.root.after(600, lambda: self._apply(True))

   ########################################################################

   def set_follow(self, idents):
      """
         use:  the list was changed elsewhere (in flightmap): shows it,
               unless the box is being typed in
      """
      self.follow = list(idents)
      if (self.entry and (self.root.focus_get() is not self.entry)):
         self.text.set(" ".join(self.follow))

   ########################################################################

   def stop(self):
      if (self.root is not None):
         try:
            self.root.destroy()
         except self.tk.TclError:
            pass
         self.root = None

   ########################################################################

   def _close(self):
      self.closed = True

   ########################################################################

   def _configure(self, event):
      self.resized = True

   ########################################################################

   @staticmethod
   def hex(color):
      return("#%02x%02x%02x" % tuple(color))

   ########################################################################

   def color(self, color):
      """
         post: the LED's colour as a Tk colour string, dimmed by the
               brightness; unlit LEDs are dark grey
      """
      if (color is None):
         return(self.hex(self.OFF))
      return(self.hex([max(self.OFF[i], int(color[i] * self.scale))
                       for i in range(3)]))

   ########################################################################

   def _build(self, width, height):
      """
         use:  one LED item per pixel
      """
      c = self.canvas
      c.delete("all")
      c.configure(width = width * 6 + 12, height = height * 6 + 12)
      n         = width * height
      off       = self.color(None)
      self.leds = [c.create_rectangle(0, 0, 0, 0, fill = off, width = 0)
                   for i in range(n)]
      self.shown   = [None] * n
      self.size    = (width, height)
      self.resized = True

   ########################################################################

   def _layout(self):
      """
         use:  places every LED for the canvas's current size, centred,
               as large as fits
         imp:  whole-pixel spacing and sizes, so every LED is drawn the
               same shape
      """
      c             = self.canvas
      width, height = self.size
      cw            = max(1, c.winfo_width())
      ch            = max(1, c.winfo_height())
      pitch         = max(2, min((cw - 12) // width,
                                 (ch - 12) // height))
      ox            = (cw - pitch * width) // 2
      oy            = (ch - pitch * height) // 2
      d             = pitch - max(1, int(round(pitch * self.GAP)))
      inset         = (pitch - d) // 2
      for y in range(height):
         y0 = oy + y * pitch + inset
         for x in range(width):
            x0 = ox + x * pitch + inset
            c.coords(self.leds[y * width + x], x0, y0, x0 + d, y0 + d)
      self.resized = False

   ########################################################################

   def draw(self, matrix, status, overlay = None):
      """
         use:  shows the matrix; the logo is drawn in LEDs here, so the
               overlay (a Sixel picture) is not used
      """
      if (self.closed):
         raise(WindowClosed())
      if (self.size != (matrix.width, matrix.height)):
         self._build(matrix.width, matrix.height)
         self.root.update_idletasks()
      if (self.resized):
         self._layout()
      c = self.canvas
      i = 0
      for row in matrix.pixels:
         for color in row:
            if (color != self.shown[i]):
               c.itemconfigure(self.leds[i], fill = self.color(color))
               self.shown[i] = color
            i += 1
      if (status != self.status):
         self.label.configure(text = " " + status)
         self.status = status
      self.root.update()
      signal_ready()

   ########################################################################

   def wait(self, seconds):
      """
         use:  keeps the window responsive (moving, resizing, closing)
               while the display loop waits
      """
      end = time.time() + seconds
      while (time.time() < end):
         if (self.closed):
            raise(WindowClosed())
         self.root.update()
         if (self.resized and self.size):
            self._layout()
         time.sleep(0.02)

###########################################################################

class TextRenderer:
   """
      name: TextRenderer
      use:  plain output for terminals without colour, or ssh/logging:
            prints the card's three lines whenever the card changes
   """
   def __init__(self, display):
      self.display = display
      self.last    = None

   def start(self):
      pass

   def stop(self):
      pass

   @staticmethod
   def wait(seconds):
      time.sleep(seconds)

   ########################################################################

   def draw_card(self, lines, status):
      if (lines == self.last):
         return
      self.last = lines
      print(time.strftime("%H:%M:%S ") +
            " | ".join(l for l in lines if (l)) + f"   [{status}]",
            flush = True)

###########################################################################
###
### s t a r t    o f    e x e c u t i o n
###
###########################################################################

class MAIN(FlightApp):
   """
      name: MAIN
      use:  reads settings, starts the fetch thread and runs the display
            loop (the firmware's setup() and loop())
   """
   def __init__(self, exec_name):
      super().__init__(exec_name)
      self.flights   = []
      self.status    = "starting"
      self.lock      = threading.Lock()
      self.stop      = threading.Event()
      self.fetched   = threading.Event()
                               # flights followed, and those given on
                               # the command line (the map keeps their
                               # tags and routes shown)
      self.track     = []
      self.lock_ids  = []
                               # the Flight(s) box needs refilling (the
                               # list was changed in the map)
      self.retext    = False
                               # wakes the fetch thread early
      self.kick      = threading.Event()
                               # flightmap, started by the Map button
      self.link      = MapLink(self.set_follow)
      self.map_args  = []

   ########################################################################

   def usage(self):
      print(f"""{self.self_name} {REVISION}
usage: {self.self_name} [options] [place] [flight ...]
where options are:
   -xLAT,LON    centre of the area, e.g. -x40.484,-80.037
   -rKM         radius in km
   -cFILE       settings file (default flightwall.ini beside the
                script; created with defaults on first run)
   -dDISPLAY    half (LED matrix in the terminal, default), gui (a
                window drawn as an LED board) or text (plain lines);
                the .ini's style setting
   -gWxH        panel size in pixels for layout = classic, e.g. -g160x48
                (the wall layout is always 128x72)
   -lFILE       write the firmware's serial log to FILE
   -o           fetch once, print the flights as text and exit
   -D           demo data, no network needed
   -v           verbose log; more -v for more verbosity
   -h           help
and place is where to centre the area instead of -x: an airport code,
three letters (IATA, PIT) or four (ICAO, KPIT), or a place name in
quotes ("brighton heights, pa"). A flight is a letter and then letters
and at least one digit: an airline flight number (UA1179), callsign
(UAL1179) or tail number (N512GA); up to {MAX_FOLLOW} are followed
wherever they are, and the panel shows only them. With -dgui they can
also be typed into the Flight(s) box at the top.

Place names are looked up with OpenStreetMap's Nominatim service (data
(c) OpenStreetMap contributors, ODbL), once per name, and remembered in
flightwall_places.json. Usage policy:
https://operations.osmfoundation.org/policies/nominatim/
"Over <town>" uses GeoNames (CC BY 4.0) and airport codes OurAirports,
both downloaded once beside the script.

Ctrl+C stops it. With -dgui, the Map button opens flightmap.py (the
same flights on a map, with the planes nearby as well).""")

   ########################################################################

   def fetch_once(self, fetcher, source):
      """
         use:  one fetch: the followed flights (the panel shows only
               them), and the area's flights when nothing is followed or
               when flightmap is open (the map shows both)
      """
      with self.lock:
         track = list(self.track)
      followed = []
      nearby   = []
      found    = 0
      count    = 0
      try:
         if (track):
            states, followed = fetcher.fetch_tracked(track)
            found            = len(states)
         if ((not track) or self.link.active):
            states, nearby = fetcher.fetch_flights()
            count          = len(states)
      except FetchError as error:
         Log.line(f"fetch failed: {error}")
         with self.lock:
            self.status = f"{source}  fetch failed: {error}"
         return
      Log.line(f"followed: {found} of {len(track)}; nearby state "
               f"vectors: {count}")
      for f in followed + nearby:
         Log.line(f" {f.ident} {f.operator_icao} {f.aircraft_code} "
                  f"{f.origin.code_icao}>{f.destination.code_icao}", 1)
      with self.lock:
         if (track != self.track):
                               # the list changed while fetching: this
                               # fetch is out of date, the next is due
            return
         self.flights = followed if (track) else nearby
         self.status  = (     f"{source}  following {len(track)}, "
                              f"{found} found  "
                         if (track)
                         else f"{source}  {count} aircraft, "
                              f"{len(nearby)} identified  ")
         self.status += time.strftime("%H:%M:%S")
         status       = self.status
                               # to flightmap, if its window is open: the
                               # followed flights it can place, then the
                               # rest of those nearby
      seen = {f.state.icao24 for f in followed if (not f.missing)}
      self.link.send([f for f in followed if (not f.missing)] +
                     [f for f in nearby if (f.state.icao24 not in seen)],
                     status, track, self.lock_ids)
      self.fetched.set()

   ########################################################################

   def set_follow(self, idents):
      """
         use:  a new list of flights to follow, from the Flight(s) box
               here or in flightmap; fetched at once
      """
      idents = idents[:MAX_FOLLOW]
      with self.lock:
         if (idents == self.track):
            return
         self.track   = idents
         self.retext  = True
                               # the panel waits for the new list's
                               # flights rather than cycling the old ones
         self.flights = []
      Log.line("following " + (", ".join(idents) or "nothing"))
      self.kick.set()

   ########################################################################

   def open_map(self):
      """
         use:  the Map button (-dgui): shows flightmap, fed with this
               flightwall's flights
      """
      self.link.open(self, self.map_args)
                               # fetch the planes nearby for it now
      self.kick.set()

   ########################################################################

   def fetch_loop(self, fetcher, source, interval):
      while (not self.stop.is_set()):
         self.kick.clear()
         self.fetch_once(fetcher, source)
                               # until the next fetch is due, or the list
                               # of flights followed changes
         self.kick.wait(interval)

   ########################################################################

   def execute(self, args):
      try:
         opts, rest = getopt.gnu_getopt(args, "x:r:c:d:g:l:oDvh")
      except getopt.GetoptError as error:
         self.usage()
         raise(ExceptionClass(str(error), self.self_name, E_USAGE))
                               # airport code or place name, and flights
                               # to follow
      place, flights = self.split_args(rest)
      here     = os.path.dirname(os.path.abspath(__file__))
      ini_path = os.path.join(here, "flightwall.ini")
      override = {}
      log_path = None
      once     = False
      demo     = False
      for option, value in opts:
         try:
            if (option == "-h"):
               self.usage()
               return(E_SUCCESS)
            elif (option == "-x"):
               lat, lon = [float(v) for v in value.split(",")]
               if (not ((-90 <= lat <= 90) and (-180 <= lon <= 180))):
                  raise(ValueError(value))
               override.update({"lat": lat, "lon": lon})
            elif (option == "-r"):
               override["radius_km"] = float(value)
            elif (option == "-c"):
               ini_path = value
            elif (option == "-d"):
               if (value not in ("half", "gui", "text")):
                  raise(ValueError(value))
               override["style"] = value
            elif (option == "-g"):
               override["size"] = self.size(value)
            elif (option == "-l"):
               log_path = value
            elif (option == "-o"):
               once = True
            elif (option == "-D"):
               demo = True
            elif (option == "-v"):
               Log.verbose += 1
         except ValueError:
            raise(ExceptionClass(f"bad value for {option}: {value}",
                                 self.self_name, E_USAGE))

      if (place and ("lat" in override)):
         self.usage()
         raise(ExceptionClass("give either -x or a place, not both",
                              self.self_name, E_USAGE))
      st = self.load_settings(ini_path)
      st.update(override)
      if (place):
         st["lat"], st["lon"], label = self.locate(place)
         print(f"{self.self_name}: {place} = {label} "
               f"({st['lat']:.4f},{st['lon']:.4f})", file = sys.stderr)
                               # the wall layout is drawn for one panel
                               # size; -g sizes the classic one only
      if (st["layout"] == "wall"):
         st["width"], st["height"] = WALL_SIZE
      elif ("size" in st):
         st["width"], st["height"] = st["size"]
      if (flights):
         st["track"]   = flights
         self.lock_ids = flights
      if (len(st["track"]) > MAX_FOLLOW):
         raise(ExceptionClass(f"follow at most {MAX_FOLLOW} flights",
                              self.self_name, E_USAGE))
      self.track = list(st["track"])
                               # flightmap centred where this is, with
                               # the same settings file
      self.map_args = [f"-x{st['lat']},{st['lon']}",
                       "-c" + os.path.abspath(ini_path)]
      try:
         color = tuple(int(st["text_color"][i:i + 2], 16)
                       for i in (0, 2, 4))
      except ValueError:
         raise(ExceptionClass(f"bad text_color {st['text_color']}",
                              self.self_name))
      if ((st["style"] == "gui") and (not once) and
          (not os.environ.get(DETACHED_ENV))):
                               # settings and place were checked above, in
                               # this console; the window runs on its own
         started = self.detach(args)
         if (started is not None):
            return(started)
      if (log_path):
         try:
            Log.handle = open(log_path, "a", encoding = "utf-8")
         except OSError as error:
            raise(ExceptionClass(f"cannot open {log_path}: {error}",
                                 self.self_name))
      elif (once or (st["style"] == "text")):
         Log.handle = sys.stderr if (Log.verbose) else None

      fetcher, source = self.build_fetcher(st, demo)
      if ((st["layout"] == "wall") and (not demo)):
                               # one-time downloads, done now rather than
                               # inside the first fetch behind the panel
         for what, path, loader, needed in (
                ("town list (GeoNames, about 10 MB)", "cities1000.zip",
                 PlaceIndex._load, True),
                ("airport list (OurAirports, about 12 MB)", "airports.csv",
                 AirportDB._load, ("aeroapi" in source))):
            if (not needed):
               continue
            if (not os.path.isfile(data_path(path))):
               print(f"{self.self_name}: downloading the {what}, once",
                     file = sys.stderr)
            if (not loader()):
               print(f"{self.self_name}: no {what}; the bottom line will "
                     "say less", file = sys.stderr)
      display         = NeoMatrixDisplay(st["width"], st["height"],
                                         color, st)
      Log.line(f"FlightWall {source} at {st['lat']},{st['lon']} radius "
               f"{st['radius_km']} km" +
               (     f", following {', '.join(self.track)}"
                if (self.track) else ""))

      if (once):
         self.fetch_once(fetcher, source)
         print(self.status)
         for f in self.flights:
            lines = display.text_lines(f)
            ident = f.ident or f.ident_icao
            print(f"  {ident:<8} " + " | ".join(l for l in lines[:3]
                                                 if (l)))
            for line in lines[3:]:
               print(f"  {'':<8} {line}")
         return(E_SUCCESS)

      if ((st["style"] == "half") and (not enable_ansi())):
         print(f"{self.self_name}: this console cannot show colours; "
               "using -dtext", file = sys.stderr)
         st["style"] = "text"
      st["sixel"] = False
      cell        = (10, 20)
      if ((st["style"] == "half") and (st["layout"] == "wall") and
          st["show_logo"] and (st["logo_graphics"] != "leds")):
                               # ask the terminal whether it can show
                               # pictures (and how big a cell is)
         st["sixel"], cell = sixel_support()
         if (st["logo_graphics"] == "sixel"):
            st["sixel"] = True
      if (st["style"] == "gui"):
         try:
            renderer = GuiRenderer(st["brightness"], self.open_map,
                                   self.set_follow, self.track)
         except ImportError:
                               # Linux without the tk package
            print(f"{self.self_name}: no tkinter, so no window; using "
                  "-dhalf", file = sys.stderr)
            st["style"] = "half"
            enable_ansi()
      if (st["style"] != "gui"):
         renderer = (     TerminalRenderer(st["brightness"], st["sixel"],
                                           cell)
                     if (st["style"] == "half")
                     else TextRenderer(display))

      threading.Thread(target = self.fetch_loop, daemon = True,
                       args = (fetcher, source,
                               st["fetch_interval"])).start()
      renderer.start()
      try:
         self.run(renderer, display, st)
      except (KeyboardInterrupt, WindowClosed):
         pass
      finally:
         self.stop.set()
         renderer.stop()
      return(E_SUCCESS)

   ########################################################################

   def run(self, renderer, display, st):
      """
         use:  display loop; the firmware only redraws after a fetch,
               here cards cycle every display_cycle_seconds as intended
      """
      panel = isinstance(renderer, (TerminalRenderer, GuiRenderer))
      start = time.time()
      index = 0
      page  = 0
      shown = time.time()
      while (True):
         with self.lock:
            flights = list(self.flights)
            status  = self.status
            retext  = self.retext
            track   = list(self.track)
            self.retext = False
         if (retext and isinstance(renderer, GuiRenderer)):
            renderer.set_follow(track)
         now = time.time()
         if (flights):
            index = index % len(flights)
         if (flights and (now - shown >= st["cycle_seconds"])):
                               # every page of a flight, then the next
            page += 1
            if (page >= len(display.pages(flights[index]))):
               page  = 0
               index = (index + 1) % len(flights)
            shown = now
         if (flights):
            pages = display.pages(flights[index])
            page  = min(page, len(pages) - 1)
            if (len(flights) > 1):
               status = f"{index + 1}/{len(flights)}  " + status
         if (now - start < 1.5):
                               # the firmware's boot message
            display.show_message("FlightWall")
            lines = ["FlightWall"]
         elif (flights):
            display.show_flight(flights[index], pages[page])
            lines = display.text_lines(flights[index])
         else:
            display.show_loading()
            lines = ["..."]
         if (panel):
            renderer.draw(display.matrix, status, display.overlay)
         else:
            renderer.draw_card(lines, status)
         renderer.wait(0.25)

if ( __name__ == "__main__" ):
   try:
      sys.exit(MAIN(sys.argv[0]).execute(sys.argv[1:]))
   except ExceptionClass as exception:
      exception.print_error()
