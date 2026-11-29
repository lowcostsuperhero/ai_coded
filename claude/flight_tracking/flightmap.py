#!/usr/bin/python
# name: $Id: flightmap.py 5.main-5 17:33:29 29-Nov-2026 claude-opus-5-5 $
# use: flightmap: the flights flightwall knows about, drawn on a map in a
#      window; pan by dragging (or two-finger swipe, or the arrow keys),
#      zoom with the wheel (or pinch, or + and -). Run on its own it
#      fetches flights itself; started from flightwall's Map button it
#      shows the flights flightwall sends it
# usage: python flightmap.py -h
# imp: the map is drawn from Natural Earth data (public domain),
#      downloaded the first time each level of detail is needed into a
#      "mapdata" folder beside the script. The projection follows the
#      zoom: Equal Earth for the world, Lambert conformal conic for a
#      country, azimuthal equidistant for a city, blended in between.
#      Positions seen are kept in flightmap_tracks.json so a flight's
#      path survives a restart

import dataclasses
import json
import math
import os
import re
import socket
import sys
import threading
import time
                               # everything shared with flightwall.py:
                               # settings, fetchers, the wall's texts
from flightdata import *

E_SUCCESS = 0
E_FAIL    = 2
E_USAGE   = 3

MAP_URL   = ("https://raw.githubusercontent.com/nvkelso/"
             "natural-earth-vector/master")
TRACKS    = "flightmap_tracks.json"
EARTH_KM  = 6371.0

                               # the light outline scheme
OCEAN     = "#dee8f0"
LAND      = "#f4f2ec"
COAST     = "#96b2cd"
LAKE      = "#dee8f0"
RIVER     = "#5a96d2"
COUNTY    = "#c8c4d0"
STATE     = "#a89cb4"
BORDER    = "#786e82"
TOWN      = "#5f5f69"
TOWN_BIG  = "#28282f"
AIRPORT   = "#46465a"
                               # the airports' target marks
AIRPORT_MARK = "#d22832"
HOME      = "#1e6ec8"
                               # planes: green at the gate, amber in the
                               # air, red arriving or landed
GATE      = (25, 150, 70)
AIR       = (240, 170, 0)
ARRIVE    = (215, 55, 45)
OTHER     = (120, 120, 130)
                               # colours a plane's own colour does not
                               # suit: amber is too light for text:
                               # {colour: (label text, route)}
SCHEME    = {AIR: ((160, 105, 0), (250, 200, 80))}
                               # a route's width where flown, and where
                               # still to fly
ROUTE_W   = (4, 2)
                               # planes between reports: see
                               # MapWindow.set_flights; each report's
                               # projection is LEG seconds ahead, and
                               # the lines take LEG seconds to fit it;
                               # flown on by speed and track up to STALE
                               # seconds after a report; a report more
                               # than JUMP km off is jumped to; a change
                               # of direction takes TURN seconds
STALE     = 90.0
LEG       = 60.0
                               # trail dots: one every DOT seconds back
                               # to TRAIL seconds ago
DOT       = 5.0
TRAIL     = 120.0
JUMP      = 30.0
TURN      = 2.0
                               # the flight card: the wall's colours made
                               # darker for a white background
CARD_TEXT  = "#28282e"
CARD_DIM   = "#78788c"
CARD_GREY  = "#a0a0a8"
CARD_BLUE  = "#1e6ec8"
CARD_GREEN = "#19964a"
CARD_RED   = "#d7372d"
CARD_LOGO  = 64
CARD_WIDTH = 300

###########################################################################
###
### s h a p e f i l e s
###
###########################################################################

def read_shapes(path):
   """
      use:  reads the lines or polygon rings of an ESRI shapefile (.shp
            only; the attributes are not needed)
      post: returns [(min lon, min lat, max lon, max lat, hole, flat
            (lon, lat, lon, lat...) tuple)]; hole is True for a polygon
            ring drawn counter-clockwise (a hole in the polygon before)
      imp:  shape types 3/5 (and their Z and M variants 13/15/23/25);
            anything else is skipped
   """
   with open(path, "rb") as handle:
      data = handle.read()
   out = []
   pos = 100
   end = len(data)
   while (pos + 8 <= end):
      length = struct.unpack_from(">i", data, pos + 4)[0] * 2
      body   = pos + 8
      pos    = body + length
      if (length < 44):
         continue
      kind = struct.unpack_from("<i", data, body)[0]
      if (kind not in (3, 5, 13, 15, 23, 25)):
         continue
      nparts, npoints = struct.unpack_from("<2i", data, body + 36)
      parts  = list(struct.unpack_from(f"<{nparts}i", data, body + 44))
      first  = body + 44 + 4 * nparts
      points = struct.unpack_from(f"<{2 * npoints}d", data, first)
      parts.append(npoints)
      for i in range(nparts):
         ring = points[2 * parts[i]:2 * parts[i + 1]]
         if (len(ring) < 4):
            continue
         xs   = ring[0::2]
         ys   = ring[1::2]
         hole = False
         if (kind in (5, 15, 25)):
                               # shoelace: outer rings run clockwise
            area = sum(xs[j] * ys[j + 1] - xs[j + 1] * ys[j]
                       for j in range(len(xs) - 1))
            hole = (area > 0)
         out.append((min(xs), min(ys), max(xs), max(ys), hole, ring))
   return(out)

###########################################################################
###
### m a p   d a t a
###
###########################################################################

                               # layer -> (Natural Earth file, polygon?)
LAYERS = {
   "land110"   : ("110m_physical/ne_110m_land", True),
   "land50"    : ("50m_physical/ne_50m_land", True),
   "land10"    : ("10m_physical/ne_10m_land", True),
   "lakes110"  : ("110m_physical/ne_110m_lakes", True),
   "lakes50"   : ("50m_physical/ne_50m_lakes", True),
   "lakes10"   : ("10m_physical/ne_10m_lakes", True),
   "lakesna10" : ("10m_physical/ne_10m_lakes_north_america", True),
   "rivers50"  : ("50m_physical/ne_50m_rivers_lake_centerlines", False),
   "rivers10"  : ("10m_physical/ne_10m_rivers_lake_centerlines", False),
   "riversna10": ("10m_physical/ne_10m_rivers_north_america", False),
   "border110" : ("110m_cultural/ne_110m_admin_0_boundary_lines_land",
                  False),
   "border50"  : ("50m_cultural/ne_50m_admin_0_boundary_lines_land",
                  False),
   "border10"  : ("10m_cultural/ne_10m_admin_0_boundary_lines_land",
                  False),
   "states50"  : ("50m_cultural/ne_50m_admin_1_states_provinces_lines",
                  False),
   "states10"  : ("10m_cultural/ne_10m_admin_1_states_provinces_lines",
                  False),
   "counties"  : ("10m_cultural/ne_10m_admin_2_counties", True)}

class MapData:
   """
      name: MapData
      use:  the map's layers, each downloaded and read the first time it
            is wanted, in the background
      usage: get(layer) returns its shapes, or None while they are still
            being fetched (on_ready is called when they arrive)
   """
   def __init__(self, on_ready):
      self.folder   = data_path("mapdata")
      self.layers   = {}
      self.busy     = set()
      self.failed   = set()
      self.lock     = threading.Lock()
      self.on_ready = on_ready
      self.queue    = []
      self.wake     = threading.Event()
      threading.Thread(target = self._worker, daemon = True).start()

   ########################################################################

   def get(self, layer):
      with self.lock:
         if (layer in self.layers):
            return(self.layers[layer])
         if ((layer not in self.busy) and (layer not in self.failed)):
            self.busy.add(layer)
            self.queue.append(layer)
            self.wake.set()
      return(None)

   ########################################################################

   def pending(self):
      with self.lock:
         return(len(self.busy))

   ########################################################################

   def _worker(self):
                               # one layer at a time: the files come from
                               # one site, and are read in turn
      while (True):
         self.wake.wait()
         with self.lock:
            if (not self.queue):
               self.wake.clear()
               continue
            layer = self.queue.pop(0)
         name, polygon = LAYERS[layer]
         path   = os.path.join(self.folder, os.path.basename(name) + ".shp")
         shapes = None
         try:
            os.makedirs(self.folder, exist_ok = True)
            if (ensure_download(f"{MAP_URL}/{name}.shp", path, 3650)):
               shapes = read_shapes(path)
         except (OSError, struct.error, ValueError) as error:
            Log.line(f"MapData: {layer}: {error}")
         with self.lock:
            self.busy.discard(layer)
            if (shapes is None):
               self.failed.add(layer)
            else:
               self.layers[layer] = shapes
         self.on_ready()

###########################################################################
###
### p r o j e c t i o n
###
###########################################################################

def wrap(degrees):
   """
      post: an angle in degrees brought into -180..180
   """
   return((degrees + 180.0) % 360.0 - 180.0)

###########################################################################

                               # Equal Earth constants (Savric, Patterson
                               # and Jenny, 2018)
EE_A1, EE_A2, EE_A3, EE_A4 = 1.340264, -0.081106, 0.000893, 0.003796
EE_M = math.sqrt(3.0) / 2.0

class Projection:
   """
      name: Projection
      use:  the map's projection for a zoom (S, screen pixels per km) and
            a view centre: azimuthal equidistant around the centre when
            zoomed in on a city, Lambert conformal conic for a country,
            Equal Earth for the world, blended across the zooms between
      post: xy(lon, lat) -> km east and north of the view centre
      imp:  all three are centred on the view's longitude, so the seam
            (where the world wraps) is always on the far side of the
            Earth from what is shown
   """
                               # zooms (pixels per km) where each one
                               # takes over from the next
   LOCAL   = 2.0
   COUNTRY = 0.5
   LCC     = 0.13
   WORLD   = 0.05

   def __init__(self, scale, lat, lon):
      self.lat0 = lat
      self.lon0 = lon
      if (scale >= self.LOCAL):
         self.parts = [(1.0, self.ae)]
      elif (scale >= self.COUNTRY):
         t          = self.blend(scale, self.LOCAL, self.COUNTRY)
         self.parts = [(1.0 - t, self.ae), (t, self.lcc)]
      elif (scale >= self.LCC):
         self.parts = [(1.0, self.lcc)]
      elif (scale >= self.WORLD):
         t          = self.blend(scale, self.LCC, self.WORLD)
         self.parts = [(1.0 - t, self.lcc), (t, self.ee)]
      else:
         self.parts = [(1.0, self.ee)]
      self.p0 = math.radians(lat)
      self.sin_p0 = math.sin(self.p0)
      self.cos_p0 = math.cos(self.p0)
                               # conic: standard parallels either side of
                               # the view, same hemisphere; near the
                               # equator the cone flattens, so the city
                               # projection stands in
      self.cone = abs(lat) >= 12.0
      if (self.cone):
         sign = 1.0 if (lat > 0) else -1.0
         a    = abs(lat)
         p1   = math.radians(sign * max(5.0, a - 10.0))
         p2   = math.radians(sign * min(80.0, a + 10.0))
         t1   = math.tan(math.pi / 4 + p1 / 2)
         t2   = math.tan(math.pi / 4 + p2 / 2)
         self.n  = (math.log(math.cos(p1) / math.cos(p2)) /
                    math.log(t2 / t1))
         self.F  = math.cos(p1) * t1 ** self.n / self.n
         self.r0 = self.F / math.tan(math.pi / 4 + self.p0 / 2) ** self.n
         self.sign = sign
      x0, y0  = self.raw(lon, lat)
      self.x0 = x0
      self.y0 = y0

   ########################################################################

   @staticmethod
   def blend(scale, near, far):
      """
         post: 0 at the near zoom to 1 at the far one, eased, measured
               on a log scale since each zoom step multiplies
      """
      t = math.log(near / scale) / math.log(near / far)
      t = max(0.0, min(1.0, t))
      return(t * t * (3.0 - 2.0 * t))

   ########################################################################

   def ae(self, lon, lat):
      dl = math.radians(wrap(lon - self.lon0))
      p  = math.radians(lat)
      sp = math.sin(p)
      cp = math.cos(p)
      c  = (self.sin_p0 * sp + self.cos_p0 * cp * math.cos(dl))
      c  = math.acos(max(-1.0, min(1.0, c)))
      k  = (c / math.sin(c)) if (c > 1e-9) else 1.0
      return(EARTH_KM * k * cp * math.sin(dl),
             EARTH_KM * k * (self.cos_p0 * sp -
                             self.sin_p0 * cp * math.cos(dl)))

   ########################################################################

   def lcc(self, lon, lat):
      if (not self.cone):
         return(self.ae(lon, lat))
                               # the cone runs off to infinity at the far
                               # pole; held back there (only seen while
                               # zooming out into the world map)
      lat = (     max(lat, -60.0) if (self.sign > 0)
             else min(lat, 60.0))
      p  = math.radians(lat)
      r  = self.F / math.tan(math.pi / 4 + p / 2) ** self.n
      th = self.n * math.radians(wrap(lon - self.lon0))
      return(EARTH_KM * r * math.sin(th),
             EARTH_KM * (self.r0 - r * math.cos(th)))

   ########################################################################

   @staticmethod
   def ee_xy(dlon, lat):
      lam = math.radians(dlon)
      th  = math.asin(EE_M * math.sin(math.radians(lat)))
      t2  = th * th
      t6  = t2 * t2 * t2
      x   = (2.0 * math.sqrt(3.0) * lam * math.cos(th) /
             (3.0 * (9.0 * EE_A4 * t6 * t2 + 7.0 * EE_A3 * t6 +
                     3.0 * EE_A2 * t2 + EE_A1)))
      y   = th * (EE_A1 + EE_A2 * t2 + t6 * (EE_A3 + EE_A4 * t2))
      return(EARTH_KM * x, EARTH_KM * y)

   ########################################################################

   def ee(self, lon, lat):
      return(self.ee_xy(wrap(lon - self.lon0), lat))

   ########################################################################

   def raw(self, lon, lat):
      x = y = 0.0
      for w, fn in self.parts:
         px, py = fn(lon, lat)
         x     += w * px
         y     += w * py
      return(x, y)

   ########################################################################

   def xy(self, lon, lat):
      x, y = self.raw(lon, lat)
      return(x - self.x0, y - self.y0)

   ########################################################################

   def lonlat(self, x, y):
      """
         post: the (lon, lat) shown at (x, y) km from the view centre,
               by Newton's method on xy (the blends have no closed-form
               inverse)
      """
      lat = self.lat0 + y / 111.2
      lon = self.lon0 + x / (111.2 * max(0.2, math.cos(math.radians(
                                                         self.lat0))))
      for i in range(12):
         lat = max(-89.5, min(89.5, lat))
         fx, fy = self.xy(lon, lat)
         ex, ey = fx - x, fy - y
         if (abs(ex) + abs(ey) < 0.01):
            break
         h      = 1e-4
         ax, ay = self.xy(lon + h, lat)
         bx, by = self.xy(lon, lat + h)
         j11, j21 = (ax - fx) / h, (ay - fy) / h
         j12, j22 = (bx - fx) / h, (by - fy) / h
         det = j11 * j22 - j12 * j21
         if (abs(det) < 1e-12):
            break
         lon -= ( j22 * ex - j12 * ey) / det
         lat -= (-j21 * ex + j11 * ey) / det
      return(wrap(lon), max(-89.5, min(89.5, lat)))

###########################################################################
###
### t r a c k s
###
###########################################################################

class TrackStore:
   """
      name: TrackStore
      use:  where each flight has been seen, kept in flightmap_tracks.json
            so a path survives a restart
      imp:  a flight is its callsign plus route (tomorrow's flight with
            the same number starts afresh); positions closer than 200 m
            or 10 seconds to the last are skipped; a flight is dropped
            at start-up 24 hours after it landed, or 24 hours after it
            was last seen if it was never seen landing
   """
   def __init__(self):
      self.path  = data_path(TRACKS)
      self.lock  = threading.Lock()
      self.data  = {}
      self.dirty = False
      self.saved = time.time()
      try:
         with open(self.path, "r", encoding = "utf-8") as handle:
            self.data = json.load(handle)
      except (OSError, ValueError):
         self.data = {}
      now  = time.time()
      keep = {}
      for key, t in self.data.items():
         end = t.get("landed") or t.get("seen") or 0
         if (now - end <= 24 * 3600):
            keep[key] = t
      self.dirty = (len(keep) != len(self.data))
      self.data  = keep

   ########################################################################

   @staticmethod
   def key(f):
      return("|".join((f.ident or f.ident_icao or f.state.registration,
                       f.origin.code_icao, f.destination.code_icao)))

   ########################################################################

   def add(self, f, landed = False):
      s = f.state
      if (math.isnan(s.lat) or math.isnan(s.lon)):
         return
      now = time.time()
      alt = (     0.0 if (s.on_ground or math.isnan(s.baro_altitude))
             else s.baro_altitude / 0.3048)
      with self.lock:
         t = self.data.setdefault(self.key(f), {"points": [], "seen": 0,
                                                "landed": 0})
         t["seen"] = now
         if (landed and (not t["landed"])):
            t["landed"] = now
         pts = t["points"]
         if (pts):
            last = pts[-1]
            if ((now - last[0] < 10) or
                (haversine_km(last[1], last[2], s.lat, s.lon) < 0.2)):
               return
         pts.append([round(now, 1), round(s.lat, 5), round(s.lon, 5),
                     round(alt)])
         self.dirty = True

   ########################################################################

   def merge(self, f, positions):
      """
         use:  adds positions from elsewhere (AeroAPI) to a flight's path
         post: the flight is marked as backfilled, so a restart does not
               pay for its track again
      """
      with self.lock:
         t = self.data.setdefault(self.key(f), {"points": [],
                                                "seen": time.time(),
                                                "landed": 0})
         t["aero"] = True
         have = {round(p[0]) for p in t["points"]}
         for when, lat, lon, alt in positions:
            if (round(when) not in have):
               t["points"].append([round(when, 1), round(lat, 5),
                                   round(lon, 5), round(alt)])
         t["points"].sort()
         self.dirty = True

   ########################################################################

   def covered(self, f):
      """
         post: returns True when the saved path needs nothing from
               AeroAPI: it was backfilled before, or it starts on the
               ground (or below 3,000 ft) within 15 km of the origin
      """
      with self.lock:
         t = self.data.get(self.key(f))
         if (not t):
            return(False)
         if (t.get("aero")):
            return(True)
         pts = t["points"]
      org = f.origin
      if ((not pts) or math.isnan(org.lat) or math.isnan(org.lon)):
         return(False)
      when, lat, lon, alt = pts[0]
      return((alt - (org.elev_ft or 0.0) < 3000) and
             (haversine_km(lat, lon, org.lat, org.lon) <= 15))

   ########################################################################

   def points(self, f):
      with self.lock:
         t = self.data.get(self.key(f))
         return(list(t["points"]) if (t) else [])

   ########################################################################

   def save(self, force = False):
      now = time.time()
      if ((not self.dirty) or ((not force) and (now - self.saved < 120))):
         return
      with self.lock:
         text       = json.dumps(self.data, separators = (",", ":"))
         self.dirty = False
      self.saved = now
      try:
         with open(self.path + ".tmp", "w", encoding = "utf-8") as handle:
            handle.write(text)
         os.replace(self.path + ".tmp", self.path)
      except OSError as error:
         Log.line(f"TrackStore: cannot write {self.path}: {error}")

###########################################################################
###
### f l i g h t s   f r o m   f l i g h t w a l l
###
###########################################################################

def flight_from_dict(d):
   d     = dict(d)
   state = StateVector(**d.pop("state", {}))
   org   = AirportInfo(**d.pop("origin", {}))
   dst   = AirportInfo(**d.pop("destination", {}))
   names = {f.name for f in dataclasses.fields(FlightInfo)}
   return(FlightInfo(state = state, origin = org, destination = dst,
                     **{k: v for k, v in d.items() if (k in names)}))

###########################################################################

class FeedServer:
   """
      name: FeedServer
      use:  listens on this computer only (127.0.0.1) for flightwall's
            messages, one JSON object a line: {"cmd": "flights",
            "flights": [...], "status": "...", "follow": [...], "lock":
            [...]} or {"cmd": "raise"}; tells flightwall when the
            flights to follow are changed here (send)
      post: the port is written to flightmap.port beside the script so
            flightwall can find it
   """
   def __init__(self, on_message):
      self.on_message = on_message
      self.conns      = []
      self.lock       = threading.Lock()
      self.sock       = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
      self.sock.bind(("127.0.0.1", 0))
      self.sock.listen(4)
      self.port = self.sock.getsockname()[1]
      self.path = data_path(PORT_FILE)
      try:
         with open(self.path, "w", encoding = "utf-8") as handle:
            json.dump({"port": self.port, "pid": os.getpid()}, handle)
      except OSError as error:
         Log.line(f"FeedServer: cannot write {self.path}: {error}")
      threading.Thread(target = self._accept, daemon = True).start()

   ########################################################################

   def _accept(self):
      while (True):
         try:
            conn, addr = self.sock.accept()
         except OSError:
            return
         threading.Thread(target = self._serve, args = (conn,),
                          daemon = True).start()

   ########################################################################

   def send(self, message):
      """
         use:  a message to every flightwall connected
      """
      data = (json.dumps(message, separators = (",", ":")) +
              "\n").encode("utf-8")
      with self.lock:
         for conn in list(self.conns):
            try:
               conn.sendall(data)
            except OSError:
               self.conns.remove(conn)

   ########################################################################

   def _serve(self, conn):
      buf = b""
      with self.lock:
         self.conns.append(conn)
      with conn:
         while (True):
            try:
               chunk = conn.recv(65536)
            except OSError:
               return
            if (not chunk):
               return
            buf += chunk
            while (b"\n" in buf):
               line, buf = buf.split(b"\n", 1)
               try:
                  self.on_message(json.loads(line.decode("utf-8")))
               except (ValueError, TypeError) as error:
                  Log.line(f"FeedServer: bad message: {error}")

   ########################################################################

   def close(self):
      try:
         self.sock.close()
      except OSError:
         pass
      try:
         with open(self.path, "r", encoding = "utf-8") as handle:
            mine = (json.load(handle).get("pid") == os.getpid())
         if (mine):
            os.remove(self.path)
      except (OSError, ValueError):
         pass

###########################################################################

###########################################################################
###
### d r a w i n g
###
###########################################################################

def hex_color(c):
   return("#%02x%02x%02x" % tuple(int(v) for v in c))

###########################################################################

def shade(c, k):
   """
      post: colour c made darker (k < 1) or lighter (k > 1, toward white)
   """
   if (k < 1.0):
      return(tuple(v * k for v in c))
   return(tuple(v + (255 - v) * (k - 1.0) for v in c))

###########################################################################

                               # plane outlines seen from above, nose up,
                               # half a length = 1; mirrored left/right
def _mirror(half):
   return(half + [(-x, y) for x, y in reversed(half)])

SHAPES = {
   "jet"   : _mirror([(0.0, -1.0), (0.08, -0.86), (0.10, -0.28),
                      (0.96, 0.14), (0.96, 0.26), (0.10, 0.06),
                      (0.07, 0.60), (0.38, 0.84), (0.38, 0.95),
                      (0.0, 0.90)]),
   "bizjet": _mirror([(0.0, -1.0), (0.08, -0.84), (0.10, -0.15),
                      (0.80, 0.22), (0.80, 0.32), (0.10, 0.18),
                      (0.18, 0.55), (0.18, 0.70), (0.07, 0.70),
                      (0.35, 0.92), (0.35, 0.99), (0.0, 0.95)]),
   "prop"  : _mirror([(0.0, -1.0), (0.09, -0.88), (0.10, -0.42),
                      (0.98, -0.36), (0.98, -0.20), (0.10, -0.16),
                      (0.06, 0.62), (0.36, 0.72), (0.36, 0.84),
                      (0.0, 0.86)]),
   "glider": _mirror([(0.0, -1.0), (0.06, -0.85), (0.07, -0.42),
                      (1.0, -0.36), (1.0, -0.28), (0.07, -0.25),
                      (0.04, 0.80), (0.30, 0.86), (0.30, 0.94),
                      (0.0, 0.95)]),
   "heli"  : [(math.cos(a) * 0.42, math.sin(a) * 0.55 - 0.15)
              for a in [i * math.pi / 8 for i in range(16)]]}
SHAPE_FOR = {"airliner": "jet", "bizjet": "bizjet", "turboprop": "prop",
             "light": "prop", "glider": "glider", "helicopter": "heli"}

###########################################################################
###
### t h e   m a p   w i n d o w
###
###########################################################################

def dead_reckon(lat, lon, speed, track, seconds):
   """
      post: (lat, lon) after flying seconds at speed (m/s) on track
            (degrees clockwise from north); unchanged when either is not
            known
      imp:  flat-earth steps: a minute and a half is a few km at most
   """
   if (math.isnan(speed) or math.isnan(track) or (seconds <= 0)):
      return(lat, lon)
   d = speed * seconds
   a = math.radians(track)
   return(lat + d * math.cos(a) / 111320.0,
          lon + d * math.sin(a) /
                (111320.0 * max(0.01, math.cos(math.radians(lat)))))

###########################################################################

def smooth(points, passes = 3):
   """
      use:  rounds the corners of a line (Chaikin's corner cutting), the
            ends kept where they are
      post: returns the smoothed [(lat, lon)]
   """
   for n in range(passes):
      if (len(points) < 3):
         return(points)
      out = [points[0]]
      for (a0, b0), (a1, b1) in zip(points, points[1:]):
         out.append((0.75 * a0 + 0.25 * a1, 0.75 * b0 + 0.25 * b1))
         out.append((0.25 * a0 + 0.75 * a1, 0.25 * b0 + 0.75 * b1))
      out.append(points[-1])
      points = out
   return(points)

###########################################################################

def turn(a, b):
   """
      post: the signed angle in degrees from b to a, -180..180
   """
   return((a - b + 180.0) % 360.0 - 180.0)

###########################################################################

def rect_hits_circle(rect, p, r):
   """
      post: True when the rectangle (x0, y0, x1, y1) and the circle of
            radius r at p overlap
   """
   x0, y0, x1, y1 = rect
   dx = max(x0 - p[0], 0, p[0] - x1)
   dy = max(y0 - p[1], 0, p[1] - y1)
   return(dx * dx + dy * dy < r * r)

###########################################################################

def rects_meet(a, b, gap = 3):
   """
      post: True when two rectangles overlap or come within gap pixels
   """
   return((a[0] < b[2] + gap) and (b[0] < a[2] + gap) and
          (a[1] < b[3] + gap) and (b[1] < a[3] + gap))

###########################################################################

def rect_hits_line(rect, line):
   """
      post: True when the polyline [x0, y0, x1, y1, ...] crosses or runs
            inside the rectangle
   """
   x0, y0, x1, y1 = rect
   for i in range(0, len(line) - 2, 2):
      ax, ay, bx, by = line[i:i + 4]
      if ((max(ax, bx) < x0) or (min(ax, bx) > x1) or
          (max(ay, by) < y0) or (min(ay, by) > y1)):
         continue
                               # clip the segment to the rectangle
                               # (Liang-Barsky): any part left inside?
      t0, t1 = 0.0, 1.0
      dx, dy = bx - ax, by - ay
      inside = True
      for pp, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0),
                    (dy, y1 - ay)):
         if (pp == 0):
            if (q < 0):
               inside = False
               break
            continue
         r = q / pp
         if (pp < 0):
            t0 = max(t0, r)
         else:
            t1 = min(t1, r)
         if (t0 > t1):
            inside = False
            break
      if (inside):
         return(True)
   return(False)

###########################################################################

def card_picture(width, height, rows, size = CARD_LOGO):
   """
      use:  shrinks a logo (RGBA rows) to fit size x size by averaging,
            laid on white
      post: returns (w, h, rows of "#rrggbb") for a Tk PhotoImage
   """
   scale = max(1.0, max(width, height) / float(size))
   w     = max(1, int(round(width / scale)))
   h     = max(1, int(round(height / scale)))
   out   = []
   for ty in range(h):
      y0   = int(ty * scale)
      y1   = min(height, max(y0 + 1, int((ty + 1) * scale)))
      line = []
      for tx in range(w):
         x0 = int(tx * scale)
         x1 = min(width, max(x0 + 1, int((tx + 1) * scale)))
         r  = g = b = n = 0
         for y in range(y0, y1):
            for x in range(x0, x1):
               pr, pg, pb, pa = rows[y][x]
                               # over white: what is see-through shows
                               # the card behind it
               r += (pr * pa + 255 * (255 - pa)) // 255
               g += (pg * pa + 255 * (255 - pa)) // 255
               b += (pb * pa + 255 * (255 - pa)) // 255
               n += 1
         line.append("#%02x%02x%02x" % (r // n, g // n, b // n))
      out.append(line)
   return((w, h, out))

###########################################################################

class MapWindow:
   """
      name: MapWindow
      use:  the map: layers drawn for the view, planes on top, hover and
            clicks, the flight card
   """
   PICK = 15
   SIZE = 13

   def __init__(self, st, app):
      import tkinter
      self.tk      = tkinter
      self.st      = st
      self.app     = app
      self.root    = tkinter.Tk()
      self.root.title("FlightMap")
      self.root.geometry("1000x680")
                               # followed flights: the Flight(s) box's
                               # list; those whose tag and route are
                               # kept shown when they first appear (the
                               # command line's), and those done so
      self.follow   = list(st.get("track") or [])
      self.lock_ids = set(st.get("lock") or [])
      self.locked   = set()
      self.hide     = False
      self.retext   = False
      self.on_follow = None
      self._top_bar()
      self.canvas  = tkinter.Canvas(self.root, background = OCEAN,
                                    highlightthickness = 0)
      self.canvas.pack(fill = "both", expand = True)
      self.label   = tkinter.Label(self.root, anchor = "w",
                                   background = "#ebe9e4",
                                   foreground = "#55555f",
                                   font = "TkDefaultFont")
      self.label.pack(fill = "x")
      self.home     = (st["lat"], st["lon"])
      self.center   = (st["lat"], st["lon"])
                               # pixels per km; about 70 km across
      self.scale    = 14.0
      self.proj     = None
      self.data     = MapData(self._data_ready)
      self.tracks   = TrackStore()
      self.flights  = []
      self.status   = "starting"
      self.lock     = threading.Lock()
      self.fresh    = True
      self.redraw   = True
      self.hover    = None
      self.routes   = set()
      self.tags     = set()
                               # flight cards open: {plane: card}
      self.cards    = {}
                               # where the card was dragged to, kept for
                               # the next card; None: the corner
      self.card_pos = None
      self.screen   = {}
      self.drag     = None
      self.click_job = None
      self.backfill = set()
                               # airports go by their IATA codes (PIT)
                               # on the map, whatever route_codes says
      self.display  = NeoMatrixDisplay(WALL_SIZE[0], WALL_SIZE[1],
                                       (255, 255, 255),
                                       dict(st, layout = "wall",
                                            route_codes = "iata"))
      self.logos    = LogoFetcher(st["logo_url"], data_path("logos"))
      self.towns    = None
      self.airports = None
                               # airport marks drawn: [(x, y, airport)],
                               # and the one the mouse is near
      self.marks    = []
      self.near_ap  = None
                               # route lines drawn (screen points), kept
                               # clear of tags where possible
      self.lines    = []
                               # each plane's leg: {key: {"d", "a", "m",
                               # "w", "t0", "t1", "h0", "v", "hdg", "t",
                               # "hist"}}, see set_flights
      self.motion   = {}
                               # where each tag went last time
      self.spots    = {}
                               # where each plane's trail dots were put:
                               # {plane: {time / DOT: (lat, lon)}}
      self.dots     = {}
      self.frame    = 0.1
      self.drawn    = 0.0
      threading.Thread(target = self._load_places, daemon = True).start()
      c = self.canvas
      c.bind("<Configure>", lambda e: self._dirty())
      c.bind("<ButtonPress-1>", self._press)
      c.bind("<B1-Motion>", self._motion_drag)
      c.bind("<ButtonRelease-1>", self._release)
      c.bind("<Double-Button-1>", self._double)
      c.bind("<Button-3>", self._right)
      c.bind("<Motion>", self._motion)
      c.bind("<MouseWheel>", self._wheel)
      c.bind("<Shift-MouseWheel>", self._wheel)
      c.bind("<Control-MouseWheel>", self._wheel)
      c.bind("<Button-4>", lambda e: self._zoom(1.25, e.x, e.y))
      c.bind("<Button-5>", lambda e: self._zoom(0.8, e.x, e.y))
      r = self.root
                               # map keys, except while typing in the
                               # Flight(s) box
      def key(action):
         return(lambda e: None if (e.widget is self.entry) else action())
      for name, (dx, dy) in {"<Left>": (80, 0), "<Right>": (-80, 0),
                             "<Up>": (0, 80), "<Down>": (0, -80)}.items():
         r.bind(name, key(lambda dx = dx, dy = dy: self._pan(dx, dy)))
      for name in ("<plus>", "<equal>", "<KP_Add>"):
         r.bind(name, key(lambda: self._zoom(1.5)))
      for name in ("<minus>", "<KP_Subtract>"):
         r.bind(name, key(lambda: self._zoom(1 / 1.5)))
      r.bind("<Home>", key(self._go_home))
      self.closed     = False
      self.want_raise = False
      r.protocol("WM_DELETE_WINDOW", self._close)

   ########################################################################

   def _close(self):
      self.closed = True

   ########################################################################
   ###                     flights followed (top bar)                  ###
   ########################################################################

   def _top_bar(self):
      """
         use:  the strip at the top: the Flight(s) box (as stock_tracker's
               Ticker(s) box: Enter or leaving the box applies it, a
               flight deleted from it goes once typing pauses) and the
               button that hides or shows the planes not followed
      """
      tk  = self.tk
      bar = tk.Frame(self.root, background = "#ebe9e4")
      bar.pack(side = "top", fill = "x")
      tk.Label(bar, text = "Flight(s):", background = "#ebe9e4",
               foreground = CARD_TEXT,
               font = "TkDefaultFont").pack(side = "left", padx = (8, 4),
                                            pady = 5)
      self.box_text = tk.StringVar(value = " ".join(self.follow))
      self.entry    = tk.Entry(bar, textvariable = self.box_text,
                               width = 40, font = "TkDefaultFont")
      self.entry.pack(side = "left", pady = 5)
      self.others   = tk.Button(bar, text = "Hide others",
                                command = self._toggle_others, padx = 8,
                                font = "TkDefaultFont")
      self.others.pack(side = "left", padx = 8)
      tk.Label(bar, text = f"up to {MAX_FOLLOW} flights, e.g. UA1179 "
                           f"N512GA; Enter to follow",
               background = "#ebe9e4", foreground = CARD_DIM,
               font = "TkDefaultFont").pack(side = "left")
      self.typing = None
      self.entry.bind("<Return>", lambda e: self._apply())
      self.entry.bind("<FocusOut>", lambda e: self._apply())
      self.entry.bind("<KeyRelease>", self._typed)
      self.entry.bind("<Escape>", lambda e: (
                                  self.box_text.set(" ".join(self.follow)),
                                  self.root.focus_set()))
      self._others_state()

   ########################################################################

   def _apply(self, removed_only = False):
      """
         use:  makes the Flight(s) box the list of flights followed
         usage: removed_only: only when flights were deleted from it
               (typing paused), not added
      """
      self.typing = None
      want        = follow_list(self.box_text.get())
      if (want == self.follow):
         return
      if (removed_only and any((w not in self.follow) for w in want)):
         return
      self.follow = want[:MAX_FOLLOW]
      if (len(want) > MAX_FOLLOW):
         self.box_text.set(" ".join(self.follow))
      self._others_state()
      self.fresh = True
      if (self.on_follow):
         self.on_follow(list(self.follow))

   ########################################################################

   def _typed(self, event):
      if (event.keysym in ("Return", "Escape")):
         return
      if (self.typing):
         self.root.after_cancel(self.typing)
      self.typing = self.root.after(600, lambda: self._apply(True))

   ########################################################################

   def set_follow(self, idents, lock = ()):
      """
         use:  the list as flightwall has it (any thread): shown in the
               box when it changes, unless the box is being typed in
         usage: lock: flights whose tag and route are kept shown when
               they first appear
      """
      self.lock_ids |= set(lock)
      if (list(idents) != self.follow):
         self.follow = list(idents)
         self.retext = True

   ########################################################################

   def _others_state(self):
      """
         use:  the Hide/Show others button: only of use while flights are
               followed
      """
      if (not self.follow):
         self.hide = False
      self.others.configure(
         text  = "Show others" if (self.hide) else "Hide others",
         state = "normal" if (self.follow) else "disabled")

   ########################################################################

   def _toggle_others(self):
      self.hide  = not self.hide
      self._others_state()
      self.fresh = True

   ########################################################################

   def _raise(self):
      """
         use:  flightwall's Map button pressed while the map is open:
               bring the window to the front
      """
      r = self.root
      r.deiconify()
      r.lift()
      r.attributes("-topmost", True)
      r.after(300, lambda: r.attributes("-topmost", False))

   ########################################################################

   def _dirty(self):
      self.redraw = True

   ########################################################################

   def _data_ready(self):
      self.redraw = True

   ########################################################################

   def _load_places(self):
      towns = PlaceIndex.towns()
      towns.sort(key = lambda t: -t[4])
      self.towns = towns
      if (AirportDB._load()):
         self.airports = sorted(AirportDB.all, key = lambda a: a["rank"])
      else:
         self.airports = []
      self.redraw = True

   ########################################################################

   @staticmethod
   def uid(f):
      """
         post: what a plane is known by on the map (locks, cards, its
               animation): its transponder's ICAO address, which does
               not change when its route does; else its flight and route
      """
      return(f.state.icao24 or TrackStore.key(f))

   ########################################################################

   def known(self, flights):
      """
         use:  planes not looked up yet in this fetch (only a callsign)
               keep what the last fetch found out about them (route,
               airline, aircraft), with their new position
         post: returns the flights so filled in
      """
      with self.lock:
         had = {f.state.icao24: f for f in self.flights
                if (f.state.icao24)}
      out = []
      for f in flights:
         old = had.get(f.state.icao24)
         if (old and (not f.airline_display_name_full) and
             (not (f.origin.code_icao or f.origin.code_iata)) and
             (old.ident == f.ident)):
            f = dataclasses.replace(old, state = f.state)
         out.append(f)
      return(out)

   ########################################################################

   def set_flights(self, flights, status):
      """
         use:  a new report: each plane gets a new leg, flown at an even
               pace from D, where it is drawn now, straight to W, where
               the report says it will be LEG seconds from now (the next
               report, sooner than that, starts a new leg from wherever
               it is). The lines either side of the plane move to fit
               the report over LEG seconds rather than at once: see
               corners (behind) and ahead
         usage: a plane whose route, airline or aircraft was not found
               this time keeps what was found before (see known)
         imp:  a leg is {"d", "a", "w"}: D, A (where the report says it
               is now) and W, (lat, lon); {"t0", "t1"}: now and LEG
               seconds on; "h0": the heading drawn at D; "w0": where the
               line ahead's corner was drawn at D; {"v", "hdg", "t"}:
               the report's speed, track and time; "hist": the earlier
               legs' (time, D, A, speed, track), kept from leg to leg
      """
      flights = self.known(flights)
      now     = time.time()
      t1      = now + LEG
      motion  = {}
      for f in flights:
         s = f.state
         if (math.isnan(s.lat) or math.isnan(s.lon)):
            continue
         key  = self.uid(f)
         t    = s.time_position or now
         a    = dead_reckon(s.lat, s.lon, s.velocity, s.heading,
                            min(now - t, STALE))
         w    = dead_reckon(s.lat, s.lon, s.velocity, s.heading,
                            min(t1 - t, STALE))
         d    = a
         w0   = w
         h0   = s.heading
         hist = []
         old  = self.motion.get(key)
         if (old):
            olat, olon, ohdg = self.where(old, now)
            if (haversine_km(olat, olon, a[0], a[1]) <= JUMP):
                               # on from where it is drawn, with the
                               # lines as they are drawn now
               d    = (olat, olon)
               h0   = ohdg
               w0   = self.ahead(old, now)
               hist = (old["hist"] +
                       [(old["t0"], old["d"], old["a"], old["v"],
                         old["hdg"])])[-300:]
         motion[key] = {"d": d, "a": a, "w": w, "t0": now, "t1": t1,
                        "h0": h0, "w0": w0, "v": s.velocity,
                        "hdg": s.heading, "t": t, "hist": hist}
      with self.lock:
         self.flights = flights
         self.status  = status
         self.fresh   = True
         self.motion  = motion
      for f in flights:
         self.tracks.add(f, landed = (self.display.phase(f)[1] ==
                                      "landed"))
                               # a flight from the command line: its tag
                               # and route are kept shown from the first
                               # time it is seen (a click hides them)
         if (f.followed and (f.followed in self.lock_ids) and
             (f.followed not in self.locked)):
            self.locked.add(f.followed)
            key = self.uid(f)
            self.tags.add(key)
            self.routes.add(key)
            self._backfill(key)

   ########################################################################

   @staticmethod
   def toward(p, q, k):
      """
         post: the point k of the way from p to q, both (lat, lon)
      """
      return((p[0] + (q[0] - p[0]) * k, p[1] + turn(q[1], p[1]) * k))

   ########################################################################

   @staticmethod
   def bearing(p, q):
      """
         post: the direction from p to q, degrees clockwise from north
      """
      c = math.cos(math.radians(0.5 * (p[0] + q[0])))
      return(math.degrees(math.atan2(turn(q[1], p[1]) * c,
                                     q[0] - p[0])) % 360.0)

   ########################################################################

   def where(self, m, now):
      """
         use:  where a plane is drawn: on the straight line from D to W
               at an even pace, then on by its speed and track until
               STALE seconds after its report
         post: returns (lat, lon, heading); the heading is the way it is
               drawn going, turned to over TURN seconds, or the report's
               when the plane is hardly moving
      """
      if (now <= m["t1"]):
         k   = max(0.0, (now - m["t0"]) / max(0.1, m["t1"] - m["t0"]))
         pos = self.toward(m["d"], m["w"], k)
         way = (     self.bearing(m["d"], m["w"]) if (m["d"] != m["w"])
                else m["hdg"])
      else:
         pos = dead_reckon(m["w"][0], m["w"][1], m["v"], m["hdg"],
                           min(now - m["t1"],
                               max(0.0, STALE - (m["t1"] - m["t"]))))
         way = m["hdg"]
      last = m["h0"] if (not math.isnan(m["h0"])) else way
      if (math.isnan(m["v"]) or (m["v"] < 2.0) or math.isnan(way)):
         hdg = m["hdg"]
      else:
         hdg = (last + turn(way, last) *
                min(1.0, (now - m["t0"]) / TURN)) % 360.0
      return(pos[0], pos[1], hdg)

   ########################################################################

   def ahead(self, m, now):
      """
         post: the corner of the line ahead, (lat, lon): moving from
               where it was drawn when the report came (w0) to W in LEG
               seconds, so the next minute's line moves to fit the
               report over a minute
      """
      return(self.toward(m["w0"], m["w"],
                         min(1.0, max(0.0, now - m["t0"]) / LEG)))

   ########################################################################

   def corners(self, m, now):
      """
         use:  the flown line up to the plane: a corner for each report,
               somewhere between where the plane was drawn when it came
               (D) and where it really was (A), never further from A
               than the plane is now from where it really is; so the
               line keeps pace with the plane: its newest part runs
               alongside it, the older part lies on the reports, and
               the line settles onto them as the plane does.
               Where a report moved the line (a step), the minute of
               line before the step is lifted over the next minute to
               meet it: the corner before the step all the way, those a
               minute before it not at all, so a step becomes a slope.
               All of this is for the last minute only: each corner
               moves over to its report's position as it ages, and is
               there once a minute old, so older line shows the path
               really flown
         post: [(time, lat, lon)]
      """
      def metres(p, q):
         c = math.cos(math.radians(0.5 * (p[0] + q[0])))
         return(111320.0 * math.hypot(q[0] - p[0], turn(q[1], p[1]) * c))
      plat, plon, hdg = self.where(m, now)
                               # where the plane really is now
      real = dead_reckon(m["a"][0], m["a"][1], m["v"], m["hdg"],
                         min(now - m["t0"],
                             max(0.0, STALE - (m["t0"] - m["t"]))))
      off  = metres((plat, plon), real)
      legs = m["hist"] + [(m["t0"], m["d"], m["a"], m["v"], m["hdg"])]
      base = []
      for t, d, a, v, trk in legs:
         was = metres(d, a)
         k   = 0.0 if (was <= off) else 1.0 - off / was
         base.append(self.toward(d, a, k))
                               # the steps: each corner against where the
                               # one before would have flown on to
      lift = [[0.0, 0.0] for p in base]
      for i in range(1, len(base)):
         t0, d, a, v, trk = legs[i - 1]
         t1 = legs[i][0]
         go = dead_reckon(base[i - 1][0], base[i - 1][1], v, trk, t1 - t0)
         sl = base[i][0] - go[0]
         so = turn(base[i][1], go[1])
                               # over the minute after the step
         grow = min(1.0, max(0.0, now - t1) / LEG)
         for j in range(i - 1, -1, -1):
            back = t0 - legs[j][0]
            if (back >= LEG):
               break
            k = grow * (1.0 - back / LEG)
            lift[j][0] += sl * k
            lift[j][1] += so * k
      out = []
      for i in range(len(base)):
         age = max(0.0, now - legs[i][0])
         out.append((legs[i][0],) +
                    self.toward((base[i][0] + lift[i][0],
                                 base[i][1] + lift[i][1]),
                                legs[i][2], min(1.0, age / LEG)))
      return(out)

   ########################################################################

   def moving(self, now):
      """
         post: True when a plane on the map is moving, so the planes need
               drawing again
      """
      for m in self.motion.values():
         if (((now <= m["t1"]) and (m["d"] != m["w"])) or
             (now - m["t0"] < LEG) or
             ((now - m["t"] < STALE) and (not math.isnan(m["v"])) and
              (m["v"] > 1.0) and (not math.isnan(m["hdg"])))):
            return(True)
      return(False)

   ########################################################################
   ###                       view and projection                       ###
   ########################################################################

   def size(self):
      return(max(1, self.canvas.winfo_width()),
             max(1, self.canvas.winfo_height()))

   ########################################################################

   def to_screen(self, lon, lat):
      w, h = self.size()
      x, y = self.proj.xy(lon, lat)
      return(w / 2.0 + x * self.scale, h / 2.0 - y * self.scale)

   ########################################################################

   def from_screen(self, sx, sy):
      w, h = self.size()
      return(self.proj.lonlat((sx - w / 2.0) / self.scale,
                              (h / 2.0 - sy) / self.scale))

   ########################################################################

   def _pan(self, dx, dy):
      """
         use:  moves the map by (dx, dy) pixels
      """
      w, h     = self.size()
      lon, lat = self.from_screen(w / 2.0 - dx, h / 2.0 - dy)
      self.center = (lat, lon)
      self.redraw = True

   ########################################################################

   def _zoom(self, factor, sx = None, sy = None):
      """
         use:  zooms by factor, keeping the place under the pointer (or
               the centre) where it is
      """
      w, h = self.size()
      if (sx is None):
         sx, sy = w / 2.0, h / 2.0
      lon, lat   = self.from_screen(sx, sy)
                               # from about the whole world to a few
                               # streets
      self.scale = max(self.min_scale(), min(200.0, self.scale * factor))
      self.proj  = Projection(self.scale, self.center[0], self.center[1])
      x, y       = self.proj.xy(lon, lat)
                               # where that place lands now; shift the
                               # centre so it is back under the pointer
      px = w / 2.0 + x * self.scale
      py = h / 2.0 - y * self.scale
      lon2, lat2  = self.from_screen(w / 2.0 + (px - sx),
                                     h / 2.0 + (py - sy))
      self.center = (lat2, lon2)
      self.redraw = True

   ########################################################################

   def min_scale(self):
      """
         post: the zoom at which the whole world just fits the window
      """
      w, h   = self.size()
      ex, ey = Projection.ee_xy(180.0, 0.0)
      fx, fy = Projection.ee_xy(0.0, 90.0)
      return(min(w / (2.0 * ex), h / (2.0 * fy)) * 0.95)

   ########################################################################

   def _go_home(self):
      self.center = self.home
      self.redraw = True

   ########################################################################
   ###                             mouse                               ###
   ########################################################################

   def _plane_at(self, x, y):
      best = None
      for key, (px, py, f) in self.screen.items():
         d = math.hypot(px - x, py - y)
         if ((d <= self.PICK) and ((best is None) or (d < best[0]))):
            best = (d, key)
      return(best[1] if (best) else None)

   ########################################################################

   def _press(self, e):
                               # out of the Flight(s) box (which applies
                               # it), so the keys move the map again
      self.canvas.focus_set()
      self.drag = (e.x, e.y, e.x, e.y, False)

   ########################################################################

   def _motion_drag(self, e):
      if (self.drag is None):
         return
      x0, y0, lx, ly, moved = self.drag
      if ((not moved) and (abs(e.x - x0) + abs(e.y - y0) < 4)):
         return
      self.canvas.move("all", e.x - lx, e.y - ly)
      self.drag = (x0, y0, e.x, e.y, True)

   ########################################################################

   def _release(self, e):
      if (self.drag is None):
         return
      x0, y0, lx, ly, moved = self.drag
      self.drag = None
      if (moved):
         self._pan(e.x - x0, e.y - y0)
         return
      key = self._plane_at(e.x, e.y)
      if (key is None):
         return
                               # wait a moment: a double-click pins the
                               # route instead of the tag
      if (self.click_job):
         self.root.after_cancel(self.click_job)
      self.click_job = self.root.after(
                          300, lambda: self._toggle(self.tags, key))

   ########################################################################

   def _toggle(self, pinned, key):
      self.click_job = None
      if (key in pinned):
         pinned.discard(key)
      else:
         pinned.add(key)
         if (pinned is self.routes):
            self._backfill(key)
      self.redraw_planes()

   ########################################################################

   def _double(self, e):
      if (self.click_job):
         self.root.after_cancel(self.click_job)
         self.click_job = None
      key = self._plane_at(e.x, e.y)
      if (key is not None):
         self._toggle(self.routes, key)

   ########################################################################

   def _right(self, e):
      key = self._plane_at(e.x, e.y)
      if (key is not None):
         self._open_card(key)

   ########################################################################

   def _motion(self, e):
      key = self._plane_at(e.x, e.y)
      if (key != self.hover):
         self.hover = key
         self.canvas.configure(cursor = "hand2" if (key) else "")
         self.redraw_planes()
                               # a plane under the mouse wins over an
                               # airport
      ap = None if (key) else self._airport_at(e.x, e.y)
      if (ap is not self.near_ap):
         self.near_ap = ap
         self.draw_airport_tip()

   ########################################################################

   def _airport_at(self, x, y):
      """
         post: the airport whose mark is nearest x, y, within PICK
               pixels, or None
      """
      best = None
      for ax, ay, a in self.marks:
         d = math.hypot(ax - x, ay - y)
         if ((d <= self.PICK) and ((best is None) or (d < best[0]))):
            best = (d, a)
      return(best[1] if (best) else None)

   ########################################################################

   def draw_airport_tip(self):
      """
         use:  a box beside the airport the mouse is near: its IATA code
               (else ICAO) and full name
      """
      c = self.canvas
      c.delete("tip")
      a = self.near_ap
      if (a is None):
         return
      x, y = next((mx, my) for mx, my, m in self.marks if (m is a))
      code = a["iata"] or a["icao"]
      bold = ("TkDefaultFont", 9, "bold")
      t1   = c.create_text(x + 14, y - 14, text = code, anchor = "w",
                           fill = AIRPORT_MARK, font = bold, tags = "tip")
      x1   = c.bbox(t1)[2]
      t2   = c.create_text(x1 + 6, y - 14, text = a["name"],
                           anchor = "w", fill = CARD_TEXT,
                           font = ("TkDefaultFont", 9), tags = "tip")
      x0, y0, x2, y2 = c.bbox(t2)
      box  = c.create_rectangle(x + 10, y0 - 3, x2 + 5, y2 + 3,
                                fill = "white", outline = AIRPORT_MARK,
                                tags = "tip")
      c.tag_lower(box, t1)
                               # to the left of the mark when it would
                               # run off the right edge
      if (x2 + 5 > self.size()[0]):
         c.move("tip", (x - 10) - (x2 + 5), 0)

   ########################################################################

   def _wheel(self, e):
      """
         use:  a mouse wheel notch zooms; a touchpad's two-finger swipe
               (small steps) pans; a pinch (Ctrl with the wheel) zooms
         imp:  Windows sends wheel notches as multiples of 120 and
               touchpad scrolling as smaller steps
      """
      delta = e.delta
      if (delta == 0):
         return
      ctrl  = bool(e.state & 0x0004)
      shift = bool(e.state & 0x0001)
      notch = (delta % 120 == 0)
      if (ctrl or (notch and (not shift))):
         self._zoom(1.25 ** (delta / 120.0), e.x, e.y)
      elif (shift):
         self._pan(delta / 2.0, 0)
      else:
         self._pan(0, delta / 2.0)

   ########################################################################
   ###                             layers                              ###
   ########################################################################

   def layers(self):
      """
         post: [(layer, kind, fill/colour, width)] for this zoom, drawn
               in that order
      """
      s = self.scale
      res = "110" if (s < 0.02) else "50" if (s < 0.5) else "10"
      out = [("land" + res, "land", LAND, 1),
             ("lakes" + res, "water", LAKE, 1)]
      if (s >= 0.3):
         out.append(("lakesna10", "water", LAKE, 1))
      if (s >= 1.0):
         out.append(("counties", "outline", COUNTY, 1))
      if (s >= 0.02):
         out.append(("states10" if (s >= 0.5) else "states50", "line",
                     STATE, 1))
      if (s >= 0.05):
         out.append(("rivers10" if (s >= 0.5) else "rivers50", "line",
                     RIVER, 2 if (s >= 3) else 1))
      if (s >= 1.5):
         out.append(("riversna10", "line", RIVER, 2 if (s >= 3) else 1))
      out.append(("border" + res, "line", BORDER, 2 if (s >= 0.15)
                                                  else 1))
      return(out)

   ########################################################################

   def view_box(self):
      """
         post: (min lon, min lat, max lon, max lat) roughly covering the
               window, with a margin; the whole world when zoomed out
      """
      w, h = self.size()
      half = math.hypot(w, h) / 2.0 / self.scale
      if (half > 4000):
         return(-180.0, -90.0, 180.0, 90.0)
      lat, lon = self.center
      dlat = half / 111.0 * 1.3
      dlon = dlat / max(0.05, math.cos(math.radians(min(85.0, abs(lat) +
                                                        dlat))))
      if (dlon >= 180):
         return(-180.0, max(-90.0, lat - dlat), 180.0,
                min(90.0, lat + dlat))
      return(lon - dlon, max(-90.0, lat - dlat), lon + dlon,
             min(90.0, lat + dlat))

   ########################################################################

   def _visible(self, shape, box):
      x0, y0, x1, y1 = box
      if ((shape[3] < y0) or (shape[1] > y1)):
         return(False)
      if (x1 - x0 >= 360):
         return(True)
                               # the box may cross the date line
      for shift in (0.0, 360.0, -360.0):
         if ((shape[2] + shift >= x0) and (shape[0] + shift <= x1)):
            return(True)
      return(False)

   ########################################################################

   def project(self, ring, polygon, box):
      """
         post: lists of flat screen coordinates for a ring or line: one
               list, or more where it crosses the seam opposite the view
               (lines are cut there; polygons are cut along it, each
               side drawn on its own edge of the map)
         imp:  points closer than a pixel to the last one kept are
               skipped, and off-screen ones much more coarsely (they
               only have to keep a polygon's fill right)
      """
      w, h   = self.size()
      cx, cy = w / 2.0, h / 2.0
      s      = self.scale
      lon0   = self.center[1]
      fine   = 0.7 / (s * 111.0)
      coarse = max(fine * 10.0, 0.3)
      bx0, by0, bx1, by1 = box
      allbox = (bx1 - bx0 >= 360)
                               # longitudes made continuous (no jumps at
                               # the seam), relative to the view
      pts  = []
      last = None
      prev = None
      off  = 0.0
      n    = len(ring)
      for i in range(0, n, 2):
         lon = ring[i]
         lat = ring[i + 1]
         d   = wrap(lon - lon0)
         if (prev is not None):
            if (d - prev > 180.0):
               off -= 360.0
            elif (d - prev < -180.0):
               off += 360.0
         prev = d
         u    = d + off
         if ((not allbox) and
             ((lat < by0) or (lat > by1) or
              ((lon - bx0) % 360.0 > bx1 - bx0))):
            step = coarse
         else:
            step = fine
         if ((last is not None) and (abs(u - last[0]) < step) and
             (abs(lat - last[1]) < step) and (i + 2 < n)):
            continue
         last = (u, lat)
         pts.append(last)
      if (len(pts) < 2):
         return([])
      lo = min(p[0] for p in pts)
      hi = max(p[0] for p in pts)
      if (polygon and (abs(pts[-1][0] - pts[0][0]) > 180.0)):
                               # it goes right round a pole (Antarctica):
                               # close it along the pole
         pole = -90.0 if (sum(p[1] for p in pts) < 0) else 90.0
         pts += [(pts[-1][0], pole), (pts[0][0], pole)]
      xy  = self.proj.xy
      out = []
      if ((lo >= -180.0) and (hi <= 180.0)):
         pieces = [pts]
      elif (polygon):
                               # the copies either side of the seam, each
                               # cut at it
         pieces = []
         for shift in (0.0, 360.0, -360.0):
            if ((hi + shift <= -180.0) or (lo + shift >= 180.0)):
               continue
            p = [(u + shift, lat) for u, lat in pts]
            p = self.clip(p, -179.999, 1.0)
            p = self.clip(p, 179.999, -1.0)
            if (len(p) >= 3):
               pieces.append(p)
      else:
         pieces = []
         cur    = []
         for u, lat in pts:
            if ((cur) and ((u > 180.0) != (cur[-1][0] > 180.0) or
                           (u < -180.0) != (cur[-1][0] < -180.0))):
               pieces.append(cur)
               cur = []
            cur.append((wrap(u), lat))
         pieces.append(cur)
      for piece in pieces:
         flat = []
         for u, lat in piece:
            px, py = xy(lon0 + u, lat)
            flat  += [cx + px * s, cy - py * s]
         if (len(flat) >= (6 if (polygon) else 4)):
            out.append(flat)
      return(out)

   ########################################################################

   @staticmethod
   def clip(pts, edge, keep):
      """
         post: a polygon cut at the meridian edge (in view longitude),
               keeping the side where keep * (u - edge) >= 0
               (Sutherland-Hodgman against one line)
      """
      out = []
      n   = len(pts)
      for i in range(n):
         a = pts[i - 1]
         b = pts[i]
         ina = keep * (a[0] - edge) >= 0
         inb = keep * (b[0] - edge) >= 0
         if (ina != inb):
            t = (edge - a[0]) / (b[0] - a[0])
            out.append((edge, a[1] + (b[1] - a[1]) * t))
         if (inb):
            out.append(b)
      return(out)

   ########################################################################

   def draw_map(self):
      c = self.canvas
      c.delete("all")
      self.marks   = []
      self.near_ap = None
      self.proj = Projection(self.scale, self.center[0], self.center[1])
      box       = self.view_box()
      waiting   = 0
      for layer, kind, color, width in self.layers():
         shapes = self.data.get(layer)
         if (shapes is None):
            waiting += 1
            continue
         for shape in shapes:
            if (not self._visible(shape, box)):
               continue
            polygon = kind in ("land", "water")
            for pts in self.project(shape[5], polygon, box):
               if (kind == "land"):
                  c.create_polygon(pts, fill = OCEAN if (shape[4])
                                               else LAND,
                                   outline = COAST, tags = "map")
               elif (kind == "water"):
                  c.create_polygon(pts, fill = LAND if (shape[4])
                                               else LAKE,
                                   outline = COAST, tags = "map")
               elif (kind == "outline"):
                  c.create_line(pts + pts[:2], fill = color,
                                width = width, tags = "map")
               else:
                  c.create_line(pts, fill = color, width = width,
                                tags = "map")
      self.draw_places(box)
      self.draw_scale()
      self.waiting = waiting

   ########################################################################

   def draw_places(self, box):
      """
         use:  airports, towns (the bigger the further out you are) and
               home, without labels running into each other
      """
      c    = self.canvas
      w, h = self.size()
      s    = self.scale
      used = []
      def free(x0, y0, x1, y1):
         for a in used:
            if ((x0 < a[2]) and (x1 > a[0]) and (y0 < a[3]) and
                (y1 > a[1])):
               return(False)
         used.append((x0, y0, x1, y1))
         return(True)
      hx, hy = self.to_screen(self.home[1], self.home[0])
                               # airports first, home not in their way
                               # (home is often an airport: PIT, LAX)
      for a in (self.airports or []):
         rank = a["rank"]
         if ((rank > 2) or
             ((rank == 2) and (s < 6)) or ((rank == 1) and (s < 1.0)) or
             ((rank == 0) and (s < 0.1))):
            continue
         if (not ((box[1] <= a["lat"] <= box[3]))):
            continue
         x, y = self.to_screen(a["lon"], a["lat"])
         if (not ((0 <= x <= w) and (0 <= y <= h))):
            continue
         code = a["iata"] or a["icao"]
         if (not free(x - 9, y - 9, x + 10 + 7 * len(code), y + 14)):
            continue
                               # a red target: ring and dot, a little
                               # bigger than the blue one for home
         k = 8 if (rank == 0) else 7
         c.create_oval(x - k, y - k, x + k, y + k, outline = AIRPORT_MARK,
                       width = 2, tags = "map")
         c.create_oval(x - 2, y - 2, x + 2, y + 2, fill = AIRPORT_MARK,
                       outline = AIRPORT_MARK, tags = "map")
         self.marks.append((x, y, a))
         if (s >= 0.4):
            c.create_text(x + k + 4, y + 3, text = code, anchor = "w",
                          fill = AIRPORT, font = ("TkDefaultFont", 8,
                                                  "bold"), tags = "map")
                               # towns keep clear of home
      used.append((hx - 8, hy - 8, hx + 8, hy + 8))
                               # the smallest town worth a label at this
                               # zoom
      least = (     1000    if (s >= 8)
               else 20000   if (s >= 2)
               else 100000  if (s >= 0.5)
               else 500000  if (s >= 0.1)
               else 2000000)
      shown = 0
      for lat, lon, name, region, people in (self.towns or []):
         if (people < least):
            break
         if (not ((box[1] <= lat <= box[3]))):
            continue
         x, y = self.to_screen(lon, lat)
         if (not ((0 <= x <= w) and (0 <= y <= h))):
            continue
         big  = people >= least * 100
         size = 10 if (big) else 8
         if (not free(x - 3, y - 7, x + 6 + len(name) * size * 0.62,
                      y + 7)):
            continue
         c.create_oval(x - 2, y - 2, x + 2, y + 2, fill = TOWN,
                       outline = "", tags = "map")
         c.create_text(x + 5, y, text = name, anchor = "w",
                       fill = TOWN_BIG if (big) else TOWN,
                       font = ("TkDefaultFont", size,
                               "bold" if (big) else "normal"),
                       tags = "map")
         shown += 1
         if (shown > 250):
            break
                               # home's mark, unless an airport's target
                               # is there already
      if (not any((abs(mx - hx) < 8) and (abs(my - hy) < 8)
                  for mx, my, a in self.marks)):
         c.create_oval(hx - 5, hy - 5, hx + 5, hy + 5, outline = HOME,
                       width = 2, tags = "map")
         c.create_oval(hx - 1, hy - 1, hx + 1, hy + 1, fill = HOME,
                       outline = HOME, tags = "map")
      if (self.st.get("feed") is not True):
                               # the area flights are fetched for
         r = self.st["radius_km"] * s
         if (r > 12):
            c.create_oval(hx - r, hy - r, hx + r, hy + r, outline = HOME,
                          dash = (4, 4), tags = "map")

   ########################################################################

   def draw_scale(self):
      c    = self.canvas
      w, h = self.size()
                               # a round length about 120 pixels long
      want = 120.0 / self.scale
      unit = 10 ** math.floor(math.log10(want))
      km   = max(n * unit for n in (1, 2, 5) if (n * unit <= want))
      L    = km * self.scale
      x0   = 16
      y0   = h - 16
      c.create_line(x0, y0, x0 + L, y0, fill = "#64646e", width = 2,
                    tags = "map")
      for x in (x0, x0 + L / 2, x0 + L):
         c.create_line(x, y0 - 4, x, y0 + 4, fill = "#64646e",
                       tags = "map")
      text = f"{km:,.0f} km" if (km >= 1) else f"{km * 1000:,.0f} m"
      c.create_text(x0 + L + 8, y0, text = text, anchor = "w",
                    fill = "#64646e", tags = "map")

   ########################################################################
   ###                             planes                              ###
   ########################################################################

   def color(self, f):
      state = self.display.phase(f)[1]
      if (state in ("approach", "landing", "landed")):
         return(ARRIVE)
      if (state == "origin"):
         return(GATE)
      if (not f.state.on_ground):
         return(AIR)
      return(OTHER)

   ########################################################################

   def ident(self, f):
      return(self.display.flight_label(f) or f.state.callsign or
             f.state.icao24)

   ########################################################################

   def plane(self, x, y, heading, kind, color):
      c     = self.canvas
      shape = SHAPES.get(SHAPE_FOR.get(kind, "jet"), SHAPES["jet"])
      a     = math.radians(heading if (not math.isnan(heading)) else 0)
      ca    = math.cos(a)
      sa    = math.sin(a)
      k     = self.SIZE
      pts   = []
      for px, py in shape:
         pts += [x + k * (px * ca - py * sa), y + k * (px * sa + py * ca)]
      c.create_polygon(pts, fill = hex_color(color), outline = "white",
                       width = 1, tags = "air")
      if (kind == "helicopter"):
         for r in (a + math.pi / 4, a - math.pi / 4):
            dx, dy = math.cos(r) * k * 1.05, math.sin(r) * k * 1.05
            c.create_line(x - dx, y - dy, x + dx, y + dy,
                          fill = hex_color(shade(color, 0.7)), width = 2,
                          tags = "air")
         tx, ty = x - sa * k * 0.95, y + ca * k * 0.95
         c.create_line(x - sa * k * 0.3, y + ca * k * 0.3, tx, ty,
                       fill = hex_color(color), width = 2, tags = "air")

   ########################################################################

   def text(self, x, y, text, color, font, anchor = "w"):
      """
         use:  text with a white edge, readable over map lines
      """
      c = self.canvas
      for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
         c.create_text(x + dx, y + dy, text = text, anchor = anchor,
                       fill = "white", font = font, tags = "air")
      c.create_text(x, y, text = text, anchor = anchor, fill = color,
                    font = font, tags = "air")

   ########################################################################

   def trail(self, f, path, here, now):
      """
         use:  the dots behind a plane: where it was at each whole
               multiple of DOT seconds (clock time) over the last TRAIL
               seconds, along the path flown (the flown line's corners,
               and before them the positions saved); so a dot stays where
               it was put while it shrinks, the oldest goes as a new one
               comes, and their spacing shows the plane's speed
         post: [(lat, lon, age in seconds)], newest first
      """
      since = path[0][0] if (path) else now
      line  = ([(p[0], p[1], p[2]) for p in self.tracks.points(f)
                if (p[0] < since)] +
               [(p[0], p[1], p[2]) for p in path] + [(now,) + here])
      line.sort(key = lambda p: p[0])
      out  = []
      j    = len(line) - 1
      last = math.floor(now / DOT) * DOT
      for k in range(0, int(TRAIL / DOT) + 1):
         t = last - k * DOT
         if ((now - t > TRAIL) or (t < line[0][0])):
            break
         while ((j > 0) and (line[j - 1][0] > t)):
            j -= 1
         if (j == 0):
            break
         (t0, la0, lo0), (t1, la1, lo1) = line[j - 1], line[j]
         u = 0.0 if (t1 <= t0) else (t - t0) / (t1 - t0)
         out.append((la0 + (la1 - la0) * u, lo0 + turn(lo1, lo0) * u,
                     now - t))
      return(out)

   ########################################################################

   def plane_label(self, x, y, heading, text, color, font):
      """
         use:  a plane's flight number, behind it and off to its right
               (starboard) side: clear of the icon and of the trail of
               dots straight behind it, whichever way it points
      """
      if (not hasattr(self, "label_font")):
         import tkinter.font
         self.label_font = tkinter.font.Font(family = font[0],
                                             size = font[1],
                                             weight = font[2])
      tw = self.label_font.measure(text)
      th = self.label_font.metrics("linespace")
      a  = math.radians(heading if (not math.isnan(heading)) else 0.0)
                               # screen directions of the tail and of
                               # the plane's right side
      ux, uy = -math.sin(a), math.cos(a)
      rx, ry = math.cos(a), math.sin(a)
                               # how far the label reaches either way
      along = abs(ux) * tw / 2.0 + abs(uy) * th / 2.0
      side  = abs(rx) * tw / 2.0 + abs(ry) * th / 2.0
                               # its near edge level with the tail, and
                               # beside the trail by a little more than
                               # the tailplane's half-span
      back  = 0.6 * self.SIZE + along
      over  = 0.5 * self.SIZE + 2 + side
      self.text(x + ux * back + rx * over, y + uy * back + ry * over,
                text, color, font, "center")

   ########################################################################

   @staticmethod
   def climb(f):
      """
         post: "↑" climbing, "↓" descending, "" level or on the ground
         imp:  under about 64 ft a minute is noise, as on the wall
      """
      r = f.state.vertical_rate
      if (f.state.on_ground or math.isnan(r)):
         return("")
      return("↑" if (r > 0.33) else "↓" if (r < -0.33) else "")

   ########################################################################

   @staticmethod
   def level(f):
      s = f.state
      if (s.on_ground):
         return("GND")
      if (math.isnan(s.baro_altitude)):
         return("---")
      return(f"{int(round(s.baro_altitude / 0.3048 / 100.0)):03d}")

   ########################################################################

   def great_circle(self, a, b):
      """
         post: points every 50 km or so along the great circle from a to
               b, both (lat, lon), as [(lat, lon)]
      """
      d = haversine_km(a[0], a[1], b[0], b[1])
      n = max(1, int(d / 50.0))
      if (n == 1):
         return([a, b])
      p1, l1 = math.radians(a[0]), math.radians(a[1])
      p2, l2 = math.radians(b[0]), math.radians(b[1])
      v1 = (math.cos(p1) * math.cos(l1), math.cos(p1) * math.sin(l1),
            math.sin(p1))
      v2 = (math.cos(p2) * math.cos(l2), math.cos(p2) * math.sin(l2),
            math.sin(p2))
      om = d / EARTH_KM
      out = []
      for i in range(n + 1):
         t  = i / float(n)
         k1 = math.sin((1 - t) * om) / math.sin(om)
         k2 = math.sin(t * om) / math.sin(om)
         x, y, z = (k1 * v1[j] + k2 * v2[j] for j in range(3))
         out.append((math.degrees(math.atan2(z, math.hypot(x, y))),
                     math.degrees(math.atan2(y, x))))
      return(out)

   ########################################################################

   def line_through(self, points, color, width):
      """
         use:  a line through (lat, lon) points, cut where it jumps
               across the seam
      """
      c   = self.canvas
      seg = []
      lon0 = self.center[1]
      prev = None
      for lat, lon in points:
         d = wrap(lon - lon0)
         if ((prev is not None) and (abs(d - prev) > 180.0)):
            if (len(seg) >= 4):
               c.create_line(seg, fill = hex_color(color), width = width,
                             tags = "air", capstyle = "round")
               self.lines.append(seg)
            seg = []
         prev = d
         seg += list(self.to_screen(lon, lat))
      if (len(seg) >= 4):
         c.create_line(seg, fill = hex_color(color), width = width,
                       tags = "air", capstyle = "round")
         self.lines.append(seg)

   ########################################################################

   def draw_route(self, f, color, here = None, path = (), ahead = None):
      """
         use:  where the flight has been (a thick line) and has yet to
               go (a thin one): the positions seen, joined by great circles
               where there are gaps, from the origin and on to the
               destination
         usage: here: where the plane is drawn, (lat, lon); path: the
               flown line's corners as drawn, [(time, lat, lon)], which
               stand in for the reports over the same time; ahead: the
               line ahead's corner, about a minute on, (lat, lon)
         imp:  the lines' corners are rounded off: smooth lines that look
               flown, not exact
      """
      s     = f.state
                               # where the plane is drawn, so the lines
                               # move with it
      here  = here or (s.lat, s.lon)
      since = path[0][0] if (path) else time.time() + 1
      seen  = ([(p[1], p[2]) for p in self.tracks.points(f)
                if (p[0] < since)] +
               [(p[1], p[2]) for p in path])
      flown = []
      org   = f.origin
      dst   = f.destination
      if (not math.isnan(org.lat)):
         flown.append((org.lat, org.lon))
      for p in seen + [here]:
         if (flown and (haversine_km(flown[-1][0], flown[-1][1],
                                     p[0], p[1]) > 60)):
            flown += self.great_circle(flown[-1], p)[1:]
         else:
            flown.append(p)
                               # corners rounded off, so the line looks
                               # flown rather than plotted
      flown = smooth(flown)
                               # one colour, a lighter shade of the
                               # plane's: thick where flown, thin ahead
      line = SCHEME.get(color, (color, shade(color, 1.55)))[1]
      if (len(flown) >= 2):
         self.line_through(flown, line, ROUTE_W[0])
      if ((not math.isnan(dst.lat)) and (not s.on_ground)):
         to = (dst.lat, dst.lon)
         if (ahead and (haversine_km(here[0], here[1], to[0], to[1]) >
                        haversine_km(ahead[0], ahead[1], to[0], to[1]))):
                               # through the next minute's corner, on to
                               # the destination
            todo = smooth([here] + self.great_circle(ahead, to), 2)
         else:
            todo = self.great_circle(here, to)
         self.line_through(todo, line, ROUTE_W[1])

   ########################################################################

   def tag_text(self, f):
      """
         post: (lines, kind): the tag's lines, flight number; flight
               level, an arrow when climbing or descending, and speed;
               origin and destination by IATA code (PIT>LAX), left out
               when neither is known; and the aircraft's ICAO type
               (B738) for the top right corner, "" when not known
      """
      v   = f.state.velocity
      org = self.display.code(f.origin)
      dst = self.display.code(f.destination)
      return([line for line in
              (self.ident(f),
               f"{self.level(f)}{self.climb(f)}  " +
               ("" if (math.isnan(v)) else f"{v * 1.943844:.0f}KT"),
               f"{org or '?'}>{dst or '?'}" if (org or dst) else "")
              if (line)],
             f.aircraft_code or f.state.type_code)

   ########################################################################

   def tag_size(self, lines, kind = ""):
      """
         post: (width, height) of the tag's box in pixels
      """
      if (not hasattr(self, "tag_fonts")):
         import tkinter.font
         self.tag_fonts = (tkinter.font.Font(family = "TkDefaultFont",
                                             size = 9, weight = "bold"),
                           tkinter.font.Font(family = "TkDefaultFont",
                                             size = 8))
      bold, plain = self.tag_fonts
                               # the flight number, then the type at the
                               # far end of the same line
      width = max([bold.measure(lines[0]) +
                   ((10 + plain.measure(kind)) if (kind) else 0)] +
                  [plain.measure(l) for l in lines[1:]])
      return(width + 10, 8 + 13 * len(lines))

   ########################################################################

   def place_tag(self, x, y, heading, size, avoid, last = None):
      """
         use:  where a tag's box goes: somewhere behind the plane, joined
               to it by a stub, clear of what avoid holds
         usage: avoid = {"planes": [(x, y)], "airports": [(x, y)],
               "boxes": [rect], "lines": [[x0, y0, x1, y1, ...]]}, the
               plane itself left out of "planes"
               last: the spot (stub, direction) it had in the frame
               before, kept unless another covers less, so a tag does
               not hop about as its plane flies
         post: returns (rect, stub, spot): rect (x0, y0, x1, y1), stub
               ((x, y), (x, y)) from just short of the plane to the box's
               edge
         imp:  tries directions from straight aft to abeam, and stubs
               from short to 1.5 times the box's height; the spot that
               covers the least wins, a plane counting most, then an
               airport, then another tag, then a route line (so a tag
               goes over a route line before anything else); a shorter
               stub, then nearer straight aft, breaks a tie
      """
      bw, bh = size
      cw, ch = self.size()
      r0     = self.SIZE + 3
      aft    = math.radians(heading if (not math.isnan(heading)) else 0)
      best   = None
      keep   = None
      stubs  = (8, (8 + 1.5 * bh) / 2.0, 1.5 * bh)
      devs   = (0, 20, -20, 40, -40, 60, -60, 80, -80, 90, -90)
      spots  = [(n, m) for n in range(len(stubs)) for m in range(len(devs))]
      if (last in spots):
         spots.remove(last)
         spots.insert(0, last)
      for n, m in spots:
         stub, dev = stubs[n], devs[m]
                               # screen direction of the tail: heading
                               # is clockwise from north (up)
         a      = aft + math.radians(dev)
         ux, uy = -math.sin(a), math.cos(a)
         ex, ey = x + ux * (r0 + stub), y + uy * (r0 + stub)
                               # the box lies beyond the stub's end,
                               # that end on its edge
         t  = min(bw / 2.0 / abs(ux) if (abs(ux) > 1e-6) else 1e9,
                  bh / 2.0 / abs(uy) if (abs(uy) > 1e-6) else 1e9)
         cx, cy = ex + ux * t, ey + uy * t
         rect   = (cx - bw / 2.0, cy - bh / 2.0,
                   cx + bw / 2.0, cy + bh / 2.0)
         cost   = (5000 * (not ((rect[0] >= 0) and (rect[1] >= 0) and
                                (rect[2] <= cw) and (rect[3] <= ch))) +
                   1000 * sum(rect_hits_circle(rect, p, self.SIZE)
                              for p in avoid["planes"]) +
                   100 * sum(rect_hits_circle(rect, p, 9)
                             for p in avoid["airports"]) +
                   10 * sum(rects_meet(rect, b) for b in avoid["boxes"]) +
                   sum(rect_hits_line(rect, l) for l in avoid["lines"]))
         score  = (cost, n, m)
         spot   = (score, rect, ((x + ux * r0, y + uy * r0), (ex, ey)),
                   (n, m))
         if ((n, m) == last):
            keep = spot
         if ((best is None) or (score < best[0])):
            best = spot
         if (cost == 0):
            break
      if (keep and (keep[0][0] <= best[0][0])):
         best = keep
      return(best[1], best[2], best[3])

   ########################################################################

   def draw_tag(self, f, color, rect, stub, lines, kind = ""):
      """
         use:  the boxed tag and its stub; the aircraft type in the top
               right corner, beside the flight number, not bold
         imp:  the text is black whatever the plane's colour; the box's
               edge and the stub take the colour
      """
      c          = self.canvas
      edge       = hex_color(color)
      x0, y0, x1, y1 = rect
      c.create_line(stub[0][0], stub[0][1], stub[1][0], stub[1][1],
                    fill = edge, width = 1, tags = "air")
      c.create_rectangle(x0, y0, x1, y1, fill = "white", outline = edge,
                         tags = "air")
      for i, line in enumerate(lines):
         c.create_text(x0 + 5, y0 + 10 + 13 * i, text = line, anchor = "w",
                       fill = "black",
                       font = self.tag_fonts[0 if (i == 0) else 1],
                       tags = "air")
      if (kind):
         c.create_text(x1 - 5, y0 + 10, text = kind, anchor = "e",
                       fill = "black", font = self.tag_fonts[1],
                       tags = "air")

   ########################################################################

   def redraw_planes(self):
      c = self.canvas
      c.delete("air")
      if (self.proj is None):
         return
      with self.lock:
         flights = list(self.flights)
         motion  = self.motion
      start = time.time()
      if (self.hide and self.follow):
         flights = [f for f in flights if (f.followed)]
      w, h   = self.size()
      screen = {}
      now    = time.time()
      font   = ("TkDefaultFont", 8, "bold")
      later  = []
                               # route lines drawn, for placing the tags
      self.lines = []
      for f in flights:
         s = f.state
         if (math.isnan(s.lat) or math.isnan(s.lon)):
            continue
         key   = self.uid(f)
         color = self.color(f)
         m     = motion.get(key)
         lat, lon, hdg = (     self.where(m, now) if (m)
                          else (s.lat, s.lon, s.heading))
                               # the flown line's corners, as drawn
         path  = self.corners(m, now) if (m) else []
         x, y  = self.to_screen(lon, lat)
         routed = (key == self.hover) or (key in self.routes)
         if (routed):
            self.draw_route(f, color, (lat, lon), path,
                            self.ahead(m, now) if (m) else None)
                               # the last few minutes, fading out; not
                               # with the route shown, whose line says
                               # the same
         pts = [] if (routed) else self.trail(f, path, (lat, lon), now)
                               # each dot stays where it was first put,
                               # whatever later corrections do to the
                               # path; dots too old are forgotten
         kept = self.dots.setdefault(key, {})
         pts  = [kept.setdefault(round((now - age) / DOT),
                                 (plat, plon)) + (age,)
                 for plat, plon, age in pts]
         for n in [n for n in kept if (now - n * DOT > TRAIL + DOT)]:
            del kept[n]
         for plat, plon, age in pts:
            tx, ty = self.to_screen(plon, plat)
                               # shrinking and fading as it ages, gone
                               # at TRAIL seconds
            k      = min(1.0, age / TRAIL)
            r      = 2.6 - 1.8 * k
            col    = hex_color(shade(color, 1.0 + 0.85 * k))
            c.create_oval(tx - r, ty - r, tx + r, ty + r, fill = col,
                          outline = "", tags = "air")
         screen[key] = (x, y, f)
         later.append((x, y, f, key, color, hdg))
      for x, y, f, key, color, hdg in later:
         if (not ((-50 <= x <= w + 50) and (-50 <= y <= h + 50))):
            continue
         kind = craft_kind(f.aircraft_code or f.state.type_code,
                           f.state.category) or "airliner"
         self.plane(x, y, hdg, kind, color)
         if ((key != self.hover) and (key not in self.tags)):
            self.plane_label(x, y, hdg, self.ident(f),
                             hex_color(SCHEME.get(color, (color,))[0]),
                             font)
                               # tags last, over the planes: the kept ones
                               # first, the one pointed at fitted in
                               # around them
      shown = [(t[0], t[1]) for t in later
               if ((-50 <= t[0] <= w + 50) and (-50 <= t[1] <= h + 50))]
      avoid = {"airports": [(mx, my) for mx, my, a in self.marks],
               "boxes"   : [],
               "lines"   : self.lines}
      tagged = sorted([t for t in later
                       if ((t[3] == self.hover) or (t[3] in self.tags))],
                      key = lambda t: t[3] == self.hover)
      for x, y, f, key, color, hdg in tagged:
         if (not ((0 <= x <= w) and (0 <= y <= h))):
            continue
         lines, kind = self.tag_text(f)
         avoid["planes"] = [p for p in shown if (p != (x, y))]
         rect, stub, spot = self.place_tag(x, y, hdg,
                                           self.tag_size(lines, kind), avoid,
                                           self.spots.get(key))
         self.spots[key]  = spot
         avoid["boxes"].append(rect)
         self.draw_tag(f, color, rect, stub, lines, kind)
      self.screen = screen
                               # trail dots of planes gone from the map
      for gone in [k for k in self.dots if (k not in screen)]:
         del self.dots[gone]
      c.tag_raise("tip")
                               # frames no closer than four times what
                               # one takes, 10 a second at most
      self.drawn = time.time()
      self.frame = max(0.1, 4.0 * (self.drawn - start))
      for card in list(self.cards.values()):
         self._draw_card(card)

   ########################################################################
   ###                          the flight card                        ###
   ########################################################################

   def _open_card(self, key):
      """
         use:  a flight card: logo, flight, route, aircraft, readings,
               what the plane is doing, and a progress bar with the
               times, in plain type; one a plane, as many as wanted,
               each dragged and closed on its own; a plane's card
               already open comes to the front
         imp:  a new card opens where the last one was dragged to, or in
               the bottom-right corner, a little down and across from
               the cards already open there
      """
      tk = self.tk
      if (key in self.cards):
         self.cards[key]["frame"].lift()
         return
      frame = tk.Frame(self.root, background = "white",
                       highlightbackground = "#9696a0",
                       highlightthickness = 1)
      top   = tk.Frame(frame, background = "white")
      top.pack(fill = "x", padx = 8, pady = (8, 2))
      logo  = tk.Canvas(top, width = CARD_LOGO, height = CARD_LOGO,
                        background = "white", highlightthickness = 0)
      logo.pack(side = "left", anchor = "n")
      close = tk.Label(top, text = "✕", background = "white",
                       foreground = CARD_DIM, cursor = "hand2",
                       font = ("TkDefaultFont", 10))
      close.pack(side = "right", anchor = "n")
      close.bind("<Button-1>", lambda e: self._close_card(key))
      head  = tk.Frame(top, background = "white")
      head.pack(side = "left", anchor = "n", padx = (10, 0))
      lab   = {}
      def label(parent, name, size, bold = False, color = CARD_TEXT,
                **place):
         lab[name] = tk.Label(parent, background = "white",
                              foreground = color, anchor = "w",
                              justify = "left",
                              font = ("TkDefaultFont", size,
                                      "bold" if (bold) else "normal"))
         lab[name].pack(anchor = "w", **place)
      label(head, "flight",   14, True, CARD_BLUE)
      label(head, "airline",  9)
      label(head, "route",    10, True)
      label(head, "aircraft", 9, False, CARD_DIM)
      grid = tk.Frame(frame, background = "white")
      grid.pack(fill = "x", padx = 8, pady = (6, 0))
      for row, pairs in enumerate(((("Altitude", "alt"),
                                    ("Speed",    "spd")),
                                   (("Climb",    "vr"),
                                    ("Track",    "trk")))):
         for col, (title, name) in enumerate(pairs):
            tk.Label(grid, text = title, background = "white",
                     foreground = CARD_DIM,
                     font = ("TkDefaultFont", 9)).grid(
                        row = row, column = col * 2, sticky = "w",
                        padx = (0 if (col == 0) else 16, 6))
            lab[name] = tk.Label(grid, background = "white",
                                 foreground = CARD_TEXT, anchor = "w",
                                 font = ("TkDefaultFont", 10, "bold"))
            lab[name].grid(row = row, column = col * 2 + 1, sticky = "w")
      label(frame, "phase", 11, True, CARD_TEXT, padx = 8,
            pady = (6, 0))
      bar  = tk.Canvas(frame, width = CARD_WIDTH, height = 38,
                       background = "white", highlightthickness = 0)
      bar.pack(padx = 8, pady = (2, 8))
      card = {"key": key, "frame": frame, "logo": logo, "labels": lab,
              "bar": bar, "shown": None, "logo_for": None,
              "photo": None, "picture": None}
      self.cards[key] = card
      self._card_draggable(card, frame, close)
                               # a little down and across from the cards
                               # already open
      step = 24 * (len(self.cards) - 1)
      if (self.card_pos):
         self._card_place(card, self.card_pos[0] + step,
                          self.card_pos[1] + step, remember = False)
      else:
         frame.place(relx = 1.0, rely = 1.0, anchor = "se",
                     x = -10 - step, y = -10 - step)
      with self.lock:
         f = next((g for g in self.flights if (self.uid(g) == key)), None)
      if (f is not None):
         threading.Thread(target = self._card_logo, args = (f, card),
                          daemon = True).start()
      self._draw_card(card)

   ########################################################################

   def _card_logo(self, f, card):
      """
         use:  finds the card's picture away from the window's thread (a
               logo may have to be downloaded)
         post: card["picture"] is ("image", (w, h, rows of "#rrggbb"))
               for an airline logo shrunk onto white, or ("kind",
               aircraft kind) for a silhouette
      """
      image = f.logo_image
      if (not image):
         logo  = self.logos.get(f)
         image = logo["image"] if (logo) else None
      if (image):
         card["picture"] = ("image", card_picture(*image))
      else:
         card["picture"] = ("kind",
                            craft_kind(f.aircraft_code or
                                       f.state.type_code,
                                       f.state.category))

   ########################################################################

   def _card_draggable(self, card, widget, close):
      """
         use:  drag and drop: pressing anywhere on the card but its close
               button and moving the mouse moves the card
      """
      if (widget is not close):
         widget.bind("<ButtonPress-1>",
                     lambda e: self._card_press(card, e))
         widget.bind("<B1-Motion>", lambda e: self._card_drag(card, e))
         widget.bind("<ButtonRelease-1>",
                     lambda e: card["frame"].configure(cursor = ""))
      for child in widget.winfo_children():
         self._card_draggable(card, child, close)

   ########################################################################

   def _card_press(self, card, event):
      frame = card["frame"]
                               # where in the card it was taken hold of
      card["grab"] = (event.x_root - frame.winfo_rootx(),
                      event.y_root - frame.winfo_rooty())
      frame.configure(cursor = "fleur")
      frame.lift()

   ########################################################################

   def _card_drag(self, card, event):
      gx, gy = card.get("grab", (0, 0))
      self._card_place(card, event.x_root - self.root.winfo_rootx() - gx,
                       event.y_root - self.root.winfo_rooty() - gy)

   ########################################################################

   def _card_place(self, card, x, y, remember = True):
      """
         use:  puts a card's top-left corner at x, y in the window, kept
               wholly inside it
         usage: remember: the next card opens here (a card dragged)
      """
      frame = card["frame"]
      self.root.update_idletasks()
      x = max(0, min(x, self.root.winfo_width() - frame.winfo_reqwidth()))
                               # not over the top bar
      y = max(self.canvas.winfo_y(),
              min(y, self.root.winfo_height() - frame.winfo_reqheight()))
      frame.place_configure(relx = 0, rely = 0, anchor = "nw", x = x,
                            y = y)
      if (remember):
         self.card_pos = (x, y)

   ########################################################################

   def _close_card(self, key):
      card = self.cards.pop(key, None)
      if (card):
         card["frame"].destroy()

   ########################################################################

   def _draw_card_logo(self, card, what):
      """
         use:  the logo, or a grey outline of the aircraft pointing up
               and to the right; nothing when the kind is not known
      """
      can        = card["logo"]
      kind, data = what
      half       = CARD_LOGO / 2.0
      can.delete("all")
      if (kind == "image"):
         w, h, rows = data
         photo      = self.tk.PhotoImage(width = w, height = h)
         photo.put(" ".join("{" + " ".join(r) + "}" for r in rows))
         card["photo"] = photo
         can.create_image(half, half, image = photo)
      elif (data in SHAPE_FOR):
         self._card_outline(can, half, data)
      elif (silhouette(data)):
         p   = 2
         off = half - LOGO_SIZE * p / 2.0
         for y, row in enumerate(silhouette(data)):
            for x, c in enumerate(row):
               if (c):
                  can.create_rectangle(off + x * p, off + y * p,
                                       off + x * p + p, off + y * p + p,
                                       fill = CARD_GREY, width = 0)

   ########################################################################

   @staticmethod
   def _card_outline(can, half, kind):
      shape = SHAPES[SHAPE_FOR[kind]]
      a     = math.radians(45)
      ca    = math.cos(a)
      sa    = math.sin(a)
      k     = half * 0.85
      pts   = []
      for px, py in shape:
         pts += [half + k * (px * ca - py * sa),
                 half + k * (px * sa + py * ca)]
      can.create_polygon(pts, fill = CARD_GREY, outline = "")

   ########################################################################

   def _draw_card(self, card):
      lab  = card["labels"]
      with self.lock:
         f = next((g for g in self.flights
                   if (self.uid(g) == card["key"])), None)
      if (f is None):
         lab["phase"].configure(text = "Out of range",
                                foreground = CARD_DIM)
         return
      if (card["picture"] and (card["logo_for"] is None)):
         card["logo_for"] = card["key"]
         self._draw_card_logo(card, card["picture"])
      d     = self.display
      org   = d.code(f.origin)
      dst   = d.code(f.destination)
      route = f"{org or '?'} → {dst or '?'}" if (org or dst) else ""
      r     = d.readings(f)
      text, state = d.phase(f)
      vr    = r["vr"]
      head  = (("flight",   self.ident(f)),
               ("airline",  f.airline_display_name_full),
               ("route",    route),
               ("aircraft", f.aircraft_display_name_full or
                            f.aircraft_display_name_short or
                            f.aircraft_code))
      shown = tuple(bool(line) for name, line in head)
      if (shown != card.get("shown")):
                               # lines with nothing to say are left out
                               # rather than left blank
         card["shown"] = shown
         for name, line in head:
            lab[name].pack_forget()
         for name, line in head:
            if (line):
               lab[name].pack(anchor = "w")
      for name, line in head:
         lab[name].configure(text = line)
      lab["alt"].configure(text = r["alt"])
      lab["spd"].configure(text = r["spd"])
      lab["trk"].configure(text = r["trk"])
                               # as on the wall: rising green, sinking
                               # red
      lab["vr"].configure(text = vr or "--",
                          foreground = (     CARD_GREEN if ("↑" in vr)
                                        else CARD_RED   if ("↓" in vr)
                                        else CARD_TEXT))
                               # the wall's colours, darker for white:
                               # blue at the gate, green in the air, red
                               # as the flight ends
      lab["phase"].configure(text = text,
                             foreground = (
                                     CARD_RED   if (state in
                                                    ("approach",
                                                     "landing",
                                                     "landed"))
                                else CARD_BLUE  if (state == "origin")
                                else CARD_GREEN if (not f.state.on_ground)
                                else CARD_TEXT))
      self._draw_card_bar(card, f, state)

   ########################################################################

   def _draw_card_bar(self, card, f, state):
      """
         use:  takeoff time, progress bar, landing time; time flown and
               time to go under the bar either side of the plane's mark
      """
      d    = self.display
      can  = card["bar"]
      font = ("TkDefaultFont", 9)
      can.delete("all")
      w    = CARD_WIDTH
      can.create_text(0, 10, text = d.clock(f.off_time) or "--:--",
                      anchor = "w", fill = CARD_TEXT, font = font)
      can.create_text(w, 10, text = d.clock(f.eta) or "--:--",
                      anchor = "e", fill = CARD_TEXT, font = font)
      x0, x1 = 46, w - 46
      lit    = CARD_RED if (state == "landed") else CARD_GREEN
      can.create_rectangle(x0, 8, x1, 12, fill = "#dcdce2", width = 0)
      if (math.isnan(f.progress)):
         return
      mx = x0 + (x1 - x0) * max(0.0, min(100.0, f.progress)) / 100.0
      can.create_rectangle(x0, 8, mx, 12, fill = lit, width = 0)
      can.create_rectangle(mx - 4, 6, mx + 4, 14, fill = lit, width = 0)
      colors                 = {GREEN: CARD_GREEN, RED: CARD_RED}
      (flown, fc), (rem, rc) = d.flight_times(f, state)
                               # kept clear of the card's edges when the
                               # mark is near either end
      mx = max(x0 + 30, min(x1 - 30, mx))
      can.create_text(mx - 6, 28, text = flown, anchor = "e",
                      fill = colors.get(fc, CARD_TEXT), font = font)
      can.create_text(mx + 6, 28, text = rem, anchor = "w",
                      fill = colors.get(rc, CARD_TEXT), font = font)

   ########################################################################
   ###                     AeroAPI for pinned routes                   ###
   ########################################################################

   def _backfill(self, key):
      """
         use:  a pinned route: asks AeroAPI (once a flight, when a key is
               set) where the flight was before flightmap saw it
      imp:  skipped when the saved path already starts at the origin
               or was backfilled before flightmap was restarted
      """
      st = self.st
      if ((not st.get("aeroapi_key")) or (key in self.backfill) or
          st.get("demo")):
         return
      self.backfill.add(key)
      with self.lock:
         f = next((g for g in self.flights if (self.uid(g) == key)), None)
      if ((f is None) or self.tracks.covered(f)):
         return
      def work():
         aero = AeroAPIFetcher(st["aeroapi_key"], 1800,
                               AeroBudget(st["aeroapi_dollars"]))
         fid  = f.fa_flight_id
         if (not fid):
            info = aero.fetch_flight_info(f.state)
            fid  = info.fa_flight_id if (info) else ""
         points = aero.fetch_track(fid)
         if (points):
            self.tracks.merge(f, points)
            self.fresh = True
      threading.Thread(target = work, daemon = True).start()

   ########################################################################
   ###                             running                             ###
   ########################################################################

   def run(self):
      """
         use:  the window's loop: redraws the map when the view or data
               changed, the planes when flights arrive, keeps the
               window responsive
      """
      first = True
      while (not self.closed):
         if (self.drag is None):
            if (self.redraw):
               self.redraw = False
               self.draw_map()
               self.redraw_planes()
            elif (self.fresh or
                  ((time.time() - self.drawn >= self.frame) and
                   self.moving(time.time()))):
               self.fresh = False
               self.redraw_planes()
         with self.lock:
            status = self.status
         waiting = self.data.pending()
         extra   = "   downloading map data..." if (waiting) else ""
         self.label.configure(text = f" {status}{extra}")
         if (self.want_raise):
            self.want_raise = False
            self._raise()
         if (self.retext):
            self.retext = False
            if (self.root.focus_get() is not self.entry):
               self.box_text.set(" ".join(self.follow))
            self._others_state()
            self.fresh = True
         self.root.update()
         if (first):
            first = False
            signal_ready()
         self.tracks.save()
         time.sleep(0.03)
      self.tracks.save(force = True)
      try:
         self.root.destroy()
      except self.tk.TclError:
         pass

###########################################################################
###
### s t a r t    o f    e x e c u t i o n
###
###########################################################################

class MAIN(FlightApp):
   """
      name: MAIN
      use:  reads flightwall's settings, then shows the map: fed by
            flightwall (-F, which its Map button uses) or fetching on
            its own
   """
   def __init__(self, exec_name):
      super().__init__(exec_name)
      self.window = None
      self.server = None
      self.stop   = threading.Event()
                               # wakes the fetch thread early
      self.kick   = threading.Event()

   ########################################################################

   def usage(self):
      print(f"""{self.self_name} {REVISION}
usage: {self.self_name} [options] [place] [flight ...]
where options are:
   -xLAT,LON    centre of the map and of the area fetched
   -rKM         radius fetched, in km (default [map] radius_km)
   -cFILE       settings file (default flightwall.ini beside the
                script)
   -lFILE       write the log to FILE
   -D           demo data, no network needed (the map itself is still
                downloaded)
   -F           take the flights from flightwall (its Map button starts
                flightmap so); otherwise flightmap fetches them itself
   -v           verbose log; more -v for more verbosity
   -h           help
and place is an airport code, three letters (IATA, PIT) or four (ICAO,
KPIT), or a place name in quotes ("brighton heights, pa"), as for
flightwall. A flight is a letter and then letters and at least one
digit (UA1179, UAL1179, N512GA): up to {MAX_FOLLOW} are followed wherever
they are, as well as the planes nearby, with their tags and routes
kept shown. The Flight(s) box at the top changes the list; Hide others
leaves only the flights followed on the map.

Mouse: drag (or two-finger swipe) to pan, wheel (or pinch) to zoom.
Point at a plane for its tag and route; click keeps the tag shown,
double-click keeps the route, right-click shows its flight card.
Keys: arrows pan, + and - zoom, Home goes back to the start.
Map data: Natural Earth (public domain), downloaded once into "mapdata"
beside the script.""")

   ########################################################################

   def on_message(self, message):
      cmd = message.get("cmd")
      if ((cmd == "flights") and (not self.window.st["feed"])):
                               # a flightwall has found this flightmap
                               # running on its own: show its flights
                               # from now on, and stop fetching
         self.stop.set()
         self.window.st["feed"] = True
         self.window.redraw     = True
      if ((cmd == "flights") and self.window):
         flights = [flight_from_dict(d) for d in message.get("flights", [])]
         self.window.set_follow(message.get("follow") or [],
                                message.get("lock") or [])
         self.window.set_flights(flights, "flightwall: " +
                                 message.get("status", ""))
      elif ((cmd == "raise") and self.window):
                               # Tk is only touched from its own thread:
                               # the window's loop does it
         self.window.want_raise = True

   ########################################################################

   def follow(self, idents):
      """
         use:  the Flight(s) box changed: flightwall is told when it
               feeds this map; otherwise the next fetch is now
      """
      if (self.window.st["feed"]):
         self.server.send({"cmd": "follow", "flights": idents})
      else:
         self.kick.set()

   ########################################################################

   def fetch_loop(self, fetcher, source, interval):
      """
         use:  flightmap on its own: the planes nearby and the flights
               followed, wherever they are
      """
      while (not self.stop.is_set()):
         self.kick.clear()
         track = list(self.window.follow)
         try:
            followed = []
            if (track):
               found, followed = fetcher.fetch_tracked(track)
               followed        = [f for f in followed if (not f.missing)]
            def partial(states, nearby):
               if ((not self.stop.is_set()) and
                   (track == self.window.follow)):
                  seen = {f.state.icao24 for f in followed}
                  self.window.set_flights(
                     followed + [f for f in nearby
                                 if (f.state.icao24 not in seen)],
                     f"{source}  {len(states)} aircraft, looking up "
                     f"routes...")
            states, nearby = fetcher.fetch_flights(partial)
            seen   = {f.state.icao24 for f in followed}
            status = (f"{source}  {len(states)} aircraft, "
                      f"{len(nearby)} identified" +
                      (     f", following {len(followed)} of "
                            f"{len(track)}" if (track) else "") +
                      "  " + time.strftime("%H:%M:%S"))
            if ((not self.stop.is_set()) and
                (track == self.window.follow)):
               self.window.set_flights(
                  followed + [f for f in nearby
                              if (f.state.icao24 not in seen)], status)
         except FetchError as error:
            Log.line(f"fetch failed: {error}")
            with self.window.lock:
               self.window.status = f"{source}  fetch failed: {error}"
                               # until the next fetch is due, or the list
                               # of flights followed changes
         self.kick.wait(interval)
         if (self.stop.is_set()):
            return

   ########################################################################

   def execute(self, args):
      try:
         opts, rest = getopt.gnu_getopt(args, "x:r:c:l:DFvh")
      except getopt.GetoptError as error:
         self.usage()
         raise(ExceptionClass(str(error), self.self_name, E_USAGE))
                               # airport code or place name, and flights
                               # to follow
      place, flights = self.split_args(rest)
      ini_path = data_path("flightwall.ini")
      override = {}
      log_path = None
      demo     = False
      feed     = False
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
               override["map_radius_km"] = float(value)
            elif (option == "-c"):
               ini_path = value
            elif (option == "-l"):
               log_path = value
            elif (option == "-D"):
               demo = True
            elif (option == "-F"):
               feed = True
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
                               # the command line's flights, else the
                               # settings file's; only the command line's
                               # get their tags and routes kept shown
      st["lock"] = list(flights)
      if (flights):
         st["track"] = flights
      st["track"] = st["track"][:MAX_FOLLOW]
      if (not os.environ.get(DETACHED_ENV)):
                               # like flightwall -dgui: a window of its
                               # own, the prompt back once it shows
         started = self.detach(args)
         if (started is not None):
            return(started)
         raise(ExceptionClass("flightmap needs tkinter (on Linux, the "
                              "python3-tk package)", self.self_name))
      if (log_path):
         try:
            Log.handle = open(log_path, "a", encoding = "utf-8")
         except OSError as error:
            raise(ExceptionClass(f"cannot open {log_path}: {error}",
                                 self.self_name))
                               # flights for the map: wall layout (for the
                               # flight card), all of them, a wider area
      st["layout"]            = "wall"
      st["show_unidentified"] = True
      st["radius_km"]         = st["map_radius_km"]
      st["demo"]              = demo
      st["feed"]              = feed
      self.window = MapWindow(st, self)
      self.window.on_follow = self.follow
      server      = FeedServer(self.on_message)
      self.server = server
      if (feed):
         self.window.status = "waiting for flightwall"
      else:
                               # no logos fetched for every plane: the
                               # card gets its own when it is opened
         fetcher, source = self.build_fetcher(dict(st, show_logo = False),
                                              demo)
                               # a busier refresh than flightwall's, so
                               # the planes move smoothly; airplanes.live
                               # allows one request a second
         interval = min(st["fetch_interval"], 15)
         if ("opensky" in source):
            interval = st["fetch_interval"]
         threading.Thread(target = self.fetch_loop, daemon = True,
                          args = (fetcher, source, interval)).start()
      try:
         self.window.run()
      except KeyboardInterrupt:
         pass
      finally:
         self.stop.set()
         self.kick.set()
         server.close()
      return(E_SUCCESS)

if ( __name__ == "__main__" ):
   try:
      sys.exit(MAIN(sys.argv[0]).execute(sys.argv[1:]))
   except ExceptionClass as exception:
      exception.print_error()
