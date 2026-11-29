#!/usr/bin/python
# name: $Id: flightdata.py 2.main-2 16:39:09 29-Nov-2026 claude-opus-5-5 $
# use: code shared by flightwall.py (the LED panel) and flightmap.py (the
#      map): settings, flight data fetchers and reference data, airline
#      logos and craft silhouettes, the LED matrix and the panel layouts,
#      and starting a window in the background
# usage: import flightdata (beside the two scripts; not run on its own)
# imp: the 5x7 font is Adafruit GFX's classic glcdfont (BSD licence,
#      Copyright (c) 2012 Adafruit Industries), the font the firmware's
#      panel uses

import configparser
import csv
import dataclasses
import datetime
import getopt
import io
import json
import math
import os
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from dataclasses import dataclass, field

E_SUCCESS = 0
E_WARN    = 1
E_FAIL    = 2
E_USAGE   = 3

REVISION   = "2.0"
USER_AGENT = "flightwall/2.0 (personal, non-commercial)"

OPENSKY_TOKEN_URL = ("https://auth.opensky-network.org/auth/realms/"
                     "opensky-network/protocol/openid-connect/token")
OPENSKY_BASE_URL  = "https://opensky-network.org"
AEROAPI_BASE_URL  = "https://aeroapi.flightaware.com/aeroapi"
                               # US dollars a result set; the track price
                               # is from a reseller's list, not yet seen
                               # on FlightAware's own price page
AEROAPI_COST_FLIGHT = 0.005
AEROAPI_COST_TRACK  = 0.012
FLIGHTWALL_CDN    = "https://cdn.theflightwall.com"
ADSB_FEEDS        = ["https://api.airplanes.live/v2",
                     "https://api.adsb.lol/v2"]
ADSBDB_BASE_URL   = "https://api.adsbdb.com/v0"
NOMINATIM_URL     = "https://nominatim.openstreetmap.org"
OURAIRPORTS_URL   = ("https://davidmegginson.github.io/ourairports-data/"
                     "airports.csv")
DETACHED_ENV      = "FLIGHTWALL_DETACHED"
                               # file the window's process writes once its
                               # window is showing (-dgui start-up check)
READY_ENV         = "FLIGHTWALL_READY"
                               # where flightmap writes the port it
                               # listens on for flightwall's flights
PORT_FILE         = "flightmap.port"
                               # most flights followed at once (each one
                               # is a lookup on every fetch)
MAX_FOLLOW        = 5
GEONAMES_URL      = "https://download.geonames.org/export/dump/cities1000.zip"

                               # mirrors the firmware's config/*.h files;
                               # written out on first run for editing
DEFAULT_INI = """\
# flightwall settings; same knobs as the firmware's config/*.h

[location]
# UserConfiguration.h: CENTER_LAT, CENTER_LON, RADIUS_KM
# (Brighton Heights, Pittsburgh; the firmware ships with San Francisco)
center_lat = 40.484
center_lon = -80.037
radius_km  = 10.0

[tracking]
# not in the firmware: up to 5 flights to follow anywhere, as if given
# on the command line (which takes their place), e.g.
# flights = UAL1179, DL402, N512GA
# (callsign, airline flight number or tail number); blank = none. The
# panel then shows only them; flightmap still shows the planes nearby
flights =

[api]
# APIConfiguration.h. Leave blank to use the free stand-ins:
# airplanes.live for positions, adsbdb.com for routes.
opensky_client_id     =
opensky_client_secret =
aeroapi_key           =
# auto | opensky | adsb       (auto: opensky if credentials are set)
state_source  = auto
# auto | aeroapi | adsbdb
#    auto:    adsbdb, plus AeroAPI (when a key is set) only for routes
#             adsbdb doesn't know or that don't fit where the plane is
#    aeroapi: AeroAPI for every flight (soon past the free allowance)
flight_source = auto
# most to spend on AeroAPI a month (UTC), in US dollars; 0 = no limit.
# The Personal tier's free $5 a month buys 1,000 flight lookups at
# $0.005 each, or about 290 flightmap route backfills (a lookup and a
# track, about $0.017)
aeroapi_monthly_dollars = 4.50
# airline/aircraft display names from TheFlightWall CDN: yes | no
use_flightwall_cdn = yes

[timing]
# TimingConfiguration.h; keep fetches at 30 s or more with OpenSky
fetch_interval_seconds = 30
display_cycle_seconds  = 3

[display]
# UserConfiguration.h; brightness 0-255 (the firmware's 5 suits real
# LEDs, a terminal needs more), text colour as RRGGBB
brightness = 255
text_color = ffffff
# icao (KJFK>EGLL, as the firmware shows) | iata (JFK>LHR)
route_codes = icao
# also show aircraft with no flight info (private/GA): yes | no
show_unidentified = no
# (-d on the command line)
# half: LED matrix with half-block pixels in the terminal
# gui:  a window drawn as an LED board (square LEDs, tight grid); the
#       window can be resized and the LEDs grow or shrink with it
# text: plain lines
style = half
# wall: logo, flight, route and %, aircraft, green progress bar with
#       takeoff/landing times, altitude/speed, track/climb, and what
#       the plane is doing, on a 128 x 72 panel (needs a terminal of
#       128 x 37). The panel is never scaled (that would blur it): a
#       smaller window cuts off its right and bottom
# classic: the firmware's three-line card on the [hardware] panel
layout = wall
# airline logo in colour: yes | no. {iata} and {icao} are replaced by
# the airline's codes; a PNG in a "logos" folder beside this script
# named <ICAO>.png or <IATA>.png is used first, if there is one
show_logo = yes
# several templates may be given, separated by commas: the first that
# has the logo is used (the larger one looks better as a picture)
logo_url  = https://images.kiwi.com/airlines/128/{iata}.png,
            https://images.kiwi.com/airlines/64/{iata}.png
# how the logo is drawn: auto (a picture if the terminal can show
# Sixel images, e.g. Windows Terminal 1.22 or later; LEDs otherwise),
# sixel or leds
logo_graphics = auto
# units: speed kt|mph|kmh|mps|mach, altitude ft|m,
# vertical rate fpm|mps, track deg|card|both
speed_unit         = kt
altitude_unit      = ft
vertical_rate_unit = fpm
track_unit         = both

[map]
# flightmap (the map window) run on its own fetches flights this far
# around the location; started from flightwall's Map button it shows
# flightwall's flights instead
radius_km = 50

[hardware]
# HardwareConfiguration.h: tile size and arrangement -> 160 x 32
# (used by layout = classic)
tile_pixel_w = 16
tile_pixel_h = 16
tiles_x      = 10
tiles_y      = 2
"""

###########################################################################
###
### f o n t
###
###########################################################################

                               # Adafruit GFX glcdfont, ASCII 32..126; five
                               # column bytes per glyph, bit 0 = top row
FONT_5X7 = bytes.fromhex(
   "000000000000005f00000007000700147f147f14242a7f2a1223130864623649562050"
   "0008070300001c2241000041221c002a1c7f1c2a08083e080800807030000808080808"
   "000060600020100804023e5149453e00427f400072494949462141494d331814127f10"
   "27454545393c4a49493141211109073649494936464949291e00001400000040340000"
   "00081422411414141414004122140802015909063e415d594e7c1211127c7f49494936"
   "3e414141227f4141413e7f494949417f090909013e414151737f0808087f00417f4100"
   "2040413f017f081422417f404040407f021c027f7f0408107f3e4141413e7f09090906"
   "3e4151215e7f09192946264949493203017f01033f4040403f1f2040201f3f4038403f"
   "631408146303047804036159494d43007f4141410204081020004141417f0402010204"
   "4040404040000307080020545478407f284444383844444428384444287f3854545418"
   "00087e090218a4a49c787f0804047800447d40002040403d007f1028440000417f4000"
   "7c047804787c080404783844444438fc1824241818242418fc7c080404084854545424"
   "04043f44243c4040207c1c2040201c3c4030403c44281028444c9090907c4464544c44"
   "0008364100000077000000413608000201020402"
   )
                               # glcdfont's cp437 glyphs 248, 24 and 25
                               # 3x5 digits for the progress bar's times,
                               # rows top to bottom, 3 pixels a row
TINY_3X5 = {"0": "111101101101111", "1": "010110010010111",
            "2": "111001111100111", "3": "111001111001111",
            "4": "101101111001001", "5": "111100111001111",
            "6": "111100111101111", "7": "111001010010010",
            "8": "111101111101111", "9": "111101111001111",
            "-": "000000111000000"}

FONT_EXTRA = {
   "\u00b0": bytes.fromhex("00000000182424180000000000000000"),
   "\u2191": bytes.fromhex("000000081c2a08080808080808000000"),
   "\u2193": bytes.fromhex("000000080808080808082a1c08000000"),
   }

FONT_EXTRA = {"°": bytes.fromhex("060f090f06"),
              "↑": bytes.fromhex("08047e0408"),
              "↓": bytes.fromhex("10207e2010")}

###########################################################################
###
### e x c e p t i o n s
###
###########################################################################

class ExceptionClass(Exception):
   """
      name: ExceptionClass
      use:  errors this program reports and exits on
   """
   def __init__(self, message, exec_name = "", exit_code = E_FAIL):
      self.message   = (     f"{exec_name}: {message}" if (exec_name)
                        else f"{message.capitalize()}")
      self.exit_code = exit_code
      super().__init__(self.message)

   ########################################################################

   def print_error(self):
      print(self.message, file = sys.stderr)
      sys.exit(self.exit_code)

###########################################################################

class FetchError(Exception):
   pass

###########################################################################
###
### l o g g i n g
###
###########################################################################

class Log:
   """
      name: Log
      use:  stands in for the firmware's Serial output; the terminal is
            busy showing the matrix, so lines go to a file (-l) or nowhere
   """
   handle  = None
   verbose = 0
   lock    = threading.Lock()

   @classmethod
   def line(cls, text, level = 0):
      if ((cls.handle is None) or (level > cls.verbose)):
         return
      with cls.lock:
         cls.handle.write(time.strftime("%H:%M:%S ") + text + "\n")
         cls.handle.flush()

###########################################################################
###
### m o d e l s
###
###########################################################################

@dataclass
class StateVector:
   """
      use: models/StateVector.h; SI units as OpenSky gives them
   """
   icao24         : str   = ""
   callsign       : str   = ""
   origin_country : str   = ""
   lat            : float = math.nan
   lon            : float = math.nan
   baro_altitude  : float = math.nan
   on_ground      : bool  = False
   velocity       : float = math.nan
   heading        : float = math.nan
   vertical_rate  : float = math.nan
   squawk         : str   = ""
   distance_km    : float = math.nan
   bearing_deg    : float = math.nan
                               # not in the firmware: the free feed knows
                               # the aircraft type, OpenSky does not
   type_code      : str   = ""
   registration   : str   = ""
                               # ADS-B emitter category (A1..A7, B1..B7),
                               # from the free feed only
   category       : str   = ""
                               # not in the firmware: when the position
                               # was reported (epoch seconds; 0 unknown),
                               # for flightmap to move the plane on from
   time_position  : float = 0.0

###########################################################################

@dataclass
class AirportInfo:
   code_icao : str   = ""
   code_iata : str   = ""
                               # position, when the source knows it; used
                               # for a tracked flight's progress
   lat       : float = math.nan
   lon       : float = math.nan
   elev_ft   : float = 0.0

###########################################################################

@dataclass
class FlightInfo:
   """
      use: models/FlightInfo.h
   """
   ident                       : str = ""
   ident_icao                  : str = ""
   ident_iata                  : str = ""
   operator_code               : str = ""
   operator_icao               : str = ""
   operator_iata               : str = ""
   aircraft_code               : str = ""
   airline_display_name_full   : str = ""
   aircraft_display_name_short : str = ""
                               # not in the firmware: "Boeing 737-900",
                               # shown when it fits
   aircraft_display_name_full  : str = ""
   origin      : AirportInfo = field(default_factory = AirportInfo)
   destination : AirportInfo = field(default_factory = AirportInfo)
   state       : StateVector = field(default_factory = StateVector)
                               # not in the firmware: logo pixels, rows of
                               # (r, g, b) or None for an unlit LED
   logo        : object      = None
                               # logo as a picture, for Sixel terminals:
                               # (width, height, RGBA rows), and its key
   logo_image  : object      = None
   logo_key    : str         = ""
                               # followed flights: progress 0..100, arrival
                               # as epoch seconds, and not-found marker
   progress    : float       = math.nan
   eta         : float       = 0.0
   missing     : bool        = False
                               # not in the firmware: the ident it is
                               # followed by (as typed), "" when it is
                               # just a plane nearby
   followed    : str         = ""
                               # takeoff time (epoch, 0 = unknown) and the
                               # town beneath the plane ("Over Erie, PA")
   off_time    : float       = 0.0
   where       : str         = ""
                               # AeroAPI's id for this flight, for its
                               # track (flightmap)
   fa_flight_id: str         = ""

###########################################################################
###
### h e l p e r s
###
###########################################################################

def haversine_km(lat1, lon1, lat2, lon2):
   """
      use: utils/GeoUtils.h haversineKm
   """
   dlat = math.radians(lat2 - lat1)
   dlon = math.radians(lon2 - lon1)
   a    = (math.sin(dlat / 2) ** 2 +
           math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
           math.sin(dlon / 2) ** 2)
   return(2 * 6371.0 * math.asin(min(1.0, math.sqrt(a))))

###########################################################################

def bearing_deg(lat1, lon1, lat2, lon2):
   """
      use: utils/GeoUtils.h computeBearingDeg
   """
   dlon = math.radians(lon2 - lon1)
   p1   = math.radians(lat1)
   p2   = math.radians(lat2)
   x    = math.sin(dlon) * math.cos(p2)
   y    = (math.cos(p1) * math.sin(p2) -
           math.sin(p1) * math.cos(p2) * math.cos(dlon))
   return((math.degrees(math.atan2(x, y)) + 360.0) % 360.0)

###########################################################################

def http_json(url, headers = None, data = None, timeout = 12):
   """
      use:  GET (or POST when data is given) and decode the json reply
      post: returns (status, decoded or None); network failures raise
            FetchError
   """
   head = {"User-Agent": USER_AGENT, "Accept": "application/json"}
   head.update(headers or {})
   request = urllib.request.Request(url, data = data, headers = head)
   try:
      with urllib.request.urlopen(request, timeout = timeout) as reply:
         return(reply.status, json.loads(reply.read().decode("utf-8")))
   except urllib.error.HTTPError as error:
      return(error.code, None)
   except (urllib.error.URLError, OSError, ValueError) as error:
      raise(FetchError(f"{urllib.parse.urlparse(url).hostname}: "
                       f"{error}"))

###########################################################################

class TtlCache:
   """
      name: TtlCache
      use:  remembers lookups so paid APIs are not asked again every fetch
   """
   def __init__(self):
      self.items = {}
      self.lock  = threading.Lock()

   ########################################################################

   def get(self, key):
      """
         post: returns (hit, value)
      """
      with self.lock:
         entry = self.items.get(key)
         if ((entry is None) or (entry[0] < time.time())):
            return(False, None)
         return(True, entry[1])

   ########################################################################

   def put(self, key, value, ttl):
      with self.lock:
         self.items[key] = (time.time() + ttl, value)

###########################################################################
###
### r e f e r e n c e    d a t a
###
###########################################################################

def data_path(name):
   """
      post: returns the path of a data file kept beside this script
   """
   return(os.path.join(os.path.dirname(os.path.abspath(__file__)), name))

###########################################################################

def ensure_download(url, path, max_age_days):
   """
      use:  downloads url to path unless a copy younger than max_age_days
            is already there
      post: returns True when path is usable (a stale copy counts when
            the download fails)
   """
   if (os.path.isfile(path) and
       (time.time() - os.path.getmtime(path) < max_age_days * 86400)):
      return(True)
   Log.line(f"downloading {url}")
   request = urllib.request.Request(url, headers = {
                "User-Agent": USER_AGENT})
   partial = path + ".part"
   try:
      with urllib.request.urlopen(request, timeout = 60) as reply, \
           open(partial, "wb") as handle:
         shutil.copyfileobj(reply, handle)
      os.replace(partial, path)
      return(True)
   except (urllib.error.URLError, OSError) as error:
      Log.line(f"download of {url} failed: {error}")
      try:
         os.remove(partial)
      except OSError:
         pass
      return(os.path.isfile(path))

###########################################################################

class AirportDB:
   """
      name: AirportDB
      use:  airport codes, names and positions from OurAirports
            (public domain), downloaded once beside the script and
            refreshed every 90 days
      imp:  loaded on first use; about 12 MB to download, a second or
            two to read
   """
   lock    = threading.Lock()
   by_iata = None
   by_icao = None
                               # every airport kept, for flightmap
   all     = []
   RANK    = {"large_airport": 0, "medium_airport": 1,
              "small_airport": 2, "seaplane_base": 3, "heliport": 4}

   @classmethod
   def _load(cls):
      with cls.lock:
         if (cls.by_iata is not None):
            return(bool(cls.by_iata))
         cls.by_iata = {}
         cls.by_icao = {}
         cls.all     = []
         path = data_path("airports.csv")
         if (not ensure_download(OURAIRPORTS_URL, path, 90)):
            return(False)
         try:
            with open(path, "r", encoding = "utf-8", newline = "") as f:
               for row in csv.DictReader(f):
                  rank = cls.RANK.get(row.get("type"), 9)
                  if (rank > 4):
                     continue
                  try:
                     info = {"name": row.get("name") or "",
                             "lat" : float(row["latitude_deg"]),
                             "lon" : float(row["longitude_deg"]),
                             "elev": float(row.get("elevation_ft") or 0),
                             "iata": (row.get("iata_code") or "").upper(),
                             "icao": (row.get("icao_code") or
                                      row.get("gps_code") or
                                      row.get("ident") or "").upper(),
                             "sched": row.get("scheduled_service") ==
                                      "yes",
                             "rank": rank}
                  except (KeyError, ValueError):
                     continue
                  cls.all.append(info)
                  if (info["iata"]):
                               # one code, several rows: the airport
                               # with airline service wins
                     old = cls.by_iata.get(info["iata"])
                     if ((old is None) or
                         ((not info["sched"], info["rank"]) <
                          (not old["sched"], old["rank"]))):
                        cls.by_iata[info["iata"]] = info
                  for code in {info["icao"],
                               (row.get("ident") or "").upper()}:
                     if (code and (code not in cls.by_icao)):
                        cls.by_icao[code] = info
         except (OSError, csv.Error) as error:
            Log.line(f"AirportDB: cannot read {path}: {error}")
         return(bool(cls.by_iata))

   ########################################################################

   @classmethod
   def iata(cls, code):
      return(cls.by_iata.get(code.upper()) if (cls._load()) else None)

   ########################################################################

   @classmethod
   def icao(cls, code):
      return(cls.by_icao.get(code.upper()) if (cls._load()) else None)

###########################################################################

                               # GeoNames admin1 codes for Canada are
                               # numbers; show the usual abbreviations
CANADA_PROVINCES = {"01": "AB", "02": "BC", "03": "MB", "04": "NB",
                    "05": "NL", "07": "NS", "08": "ON", "09": "PE",
                    "10": "QC", "11": "SK", "12": "YT", "13": "NT",
                    "14": "NU"}

class PlaceIndex:
   """
      name: PlaceIndex
      use:  "Over <town>": nearest town of 1,000+ people from GeoNames'
            cities1000 list (CC BY 4.0), downloaded once beside the
            script; looked up offline, so no geocoding service is asked
            about aircraft positions
   """
   lock  = threading.Lock()
   cells = None

   @classmethod
   def _load(cls):
      with cls.lock:
         if (cls.cells is not None):
            return(bool(cls.cells))
         cls.cells = {}
         path = data_path("cities1000.zip")
         if (not ensure_download(GEONAMES_URL, path, 180)):
            return(False)
         try:
            with zipfile.ZipFile(path) as archive:
               with archive.open("cities1000.txt") as raw:
                  for line in io.TextIOWrapper(raw, encoding = "utf-8"):
                     p = line.rstrip("\n").split("\t")
                     if (len(p) < 15):
                        continue
                     try:
                        lat = float(p[4])
                        lon = float(p[5])
                     except ValueError:
                        continue
                     cc     = p[8]
                     region = (     p[10]  if (cc == "US")
                               else CANADA_PROVINCES.get(p[10], cc)
                                           if (cc == "CA")
                               else cc)
                     key    = (int(math.floor(lat)), int(math.floor(lon)))
                     try:
                        people = int(p[14] or 0)
                     except ValueError:
                        people = 0
                     cls.cells.setdefault(key, []).append(
                        (lat, lon, p[2] or p[1], region, people))
         except (OSError, zipfile.BadZipFile, KeyError) as error:
            Log.line(f"PlaceIndex: cannot read {path}: {error}")
         return(bool(cls.cells))

   ########################################################################

   @classmethod
   def nearest(cls, lat, lon):
      """
         post: returns (name, region, distance km) of the closest town,
               or None when there is none within about 100 km
      """
      if (not cls._load()):
         return(None)
      best = None
      cy   = int(math.floor(lat))
      cx   = int(math.floor(lon))
      for dy in (-1, 0, 1):
         for dx in (-1, 0, 1):
            for plat, plon, name, region, people in cls.cells.get(
                                                       (cy + dy, cx + dx),
                                                       ()):
               d = haversine_km(lat, lon, plat, plon)
               if ((best is None) or (d < best[2])):
                  best = (name, region, d)
      return(best)

   ########################################################################

   @classmethod
   def towns(cls):
      """
         post: every town as (lat, lon, name, region, population), for
               flightmap's labels; [] when the list can't be had
      """
      if (not cls._load()):
         return([])
      return([t for cell in cls.cells.values() for t in cell])

   ########################################################################

   @classmethod
   def describe(cls, lat, lon):
      """
         post: returns "Over Moon Township, PA", "Near Erie, PA" or ""
      """
      hit = cls.nearest(lat, lon)
      if (hit is None):
         return("")
      name, region, dist = hit
      name = (name.replace(" Township", " Twp")
                  .replace("Saint ", "St. ")
                  .replace("Mount ", "Mt. "))
      if (dist <= 8):
         return(f"Over {name}, {region}")
      if (dist <= 40):
         return(f"Near {name}, {region}")
      return("")

###########################################################################

def geocode(query):
   """
      use:  turns a place name such as "brighton heights, pa" into a
            position, using OpenStreetMap's Nominatim service
      post: returns (lat, lon, label) or None when nothing matches
      imp:  one lookup per run, started by the user, and the answer is
            kept in flightwall_places.json so the same name is never
            looked up twice; see the Nominatim usage policy at
            https://operations.osmfoundation.org/policies/nominatim/
            (at most 1 request a second, an identifying User-Agent, no
            bulk or automatic lookups, credit OpenStreetMap)
   """
   key   = " ".join(query.lower().split())
   path  = data_path("flightwall_places.json")
   saved = {}
   try:
      with open(path, "r", encoding = "utf-8") as handle:
         saved = json.load(handle)
   except (OSError, ValueError):
      pass
   if (key in saved):
      lat, lon, label = saved[key]
      return(lat, lon, label)
   url = (NOMINATIM_URL + "/search?" +
          urllib.parse.urlencode({"q": query, "format": "jsonv2",
                                  "limit": 1}))
   status, reply = http_json(url)
   if ((status != 200) or (not reply)):
      return(None)
   hit   = reply[0]
   found = (float(hit["lat"]), float(hit["lon"]),
            hit.get("display_name") or query)
   saved[key] = list(found)
   try:
      with open(path, "w", encoding = "utf-8") as handle:
         json.dump(saved, handle, indent = 1)
   except OSError:
      pass
   return(found)

###########################################################################
###
### s t a t e    v e c t o r    f e t c h e r s
###
###########################################################################

class OpenSkyFetcher:
   """
      name: OpenSkyFetcher
      use:  adapters/OpenSkyFetcher: OAuth client credentials, bounding
            box query of /api/states/all, radius filter
   """
   def __init__(self, client_id, client_secret):
      self.client_id     = client_id
      self.client_secret = client_secret
      self.token         = ""
      self.token_expiry  = 0.0

   ########################################################################

   def _ensure_token(self, force = False):
                               # refresh 60 s early, as the firmware does
      if ((not force) and self.token and
          (time.time() + 60 < self.token_expiry)):
         return
      body = urllib.parse.urlencode({
                "grant_type"   : "client_credentials",
                "client_id"    : self.client_id,
                "client_secret": self.client_secret}).encode("ascii")
      status, reply = http_json(OPENSKY_TOKEN_URL, data = body, headers = {
                         "Content-Type":
                            "application/x-www-form-urlencoded"})
      if ((status != 200) or (not reply) or
          (not reply.get("access_token"))):
         raise(FetchError(f"OpenSky token request failed (HTTP {status})"))
      self.token        = reply["access_token"]
      self.token_expiry = time.time() + float(reply.get("expires_in", 1800))
      Log.line("OpenSkyFetcher: token refreshed", 1)

   ########################################################################

   def fetch_state_vectors(self, lat, lon, radius_km):
      self._ensure_token()
      lat_d = radius_km / 111.0
      lon_d = radius_km / (111.0 * max(0.01, math.cos(math.radians(lat))))
      url   = (f"{OPENSKY_BASE_URL}/api/states/all"
               f"?lamin={lat - lat_d:.4f}&lomin={lon - lon_d:.4f}"
               f"&lamax={lat + lat_d:.4f}&lomax={lon + lon_d:.4f}")
      for attempt in (1, 2):
         status, reply = http_json(url, headers = {
                            "Authorization": "Bearer " + self.token})
         if ((status == 401) and (attempt == 1)):
            self._ensure_token(True)
            continue
         break
      if (status != 200):
         raise(FetchError(f"OpenSky states/all HTTP {status}"))
      out = []
      for a in (reply or {}).get("states") or []:
         if ((not isinstance(a, list)) or (len(a) < 17) or
             (a[5] is None) or (a[6] is None)):
            continue
         s = StateVector(
                icao24         = a[0] or "",
                callsign       = (a[1] or "").strip(),
                origin_country = a[2] or "",
                lon            = a[5],
                lat            = a[6],
                baro_altitude  = math.nan if (a[7] is None) else a[7],
                on_ground      = bool(a[8]),
                velocity       = math.nan if (a[9] is None) else a[9],
                heading        = math.nan if (a[10] is None) else a[10],
                vertical_rate  = math.nan if (a[11] is None) else a[11],
                squawk         = a[14] or "",
                time_position  = float(a[3] or a[4] or time.time()))
         s.distance_km = haversine_km(lat, lon, s.lat, s.lon)
         if (s.distance_km > radius_km):
            continue
         s.bearing_deg = bearing_deg(lat, lon, s.lat, s.lon)
         out.append(s)
      return(out)

###########################################################################

class AdsbFetcher:
   """
      name: AdsbFetcher
      use:  free, keyless stand-in for OpenSky: airplanes.live point query
            (adsb.lol as fallback); converts to OpenSky's SI units
   """
   def __init__(self):
      self.last = 0.0

   ########################################################################

   def _query(self, path):
      """
         post: returns the feed's aircraft list; raises FetchError when
               no feed answers
      """
      errors = []
      for base in ADSB_FEEDS:
                               # the feeds ask for at most 1 request/s
         time.sleep(max(0.0, self.last + 1.1 - time.time()))
         self.last = time.time()
         try:
            status, reply = http_json(base + path)
         except FetchError as error:
            errors.append(str(error))
            continue
         if (status != 200):
            errors.append(f"{urllib.parse.urlparse(base).hostname}: "
                          f"HTTP {status}")
            continue
         return((reply or {}).get("ac") or [])
      raise(FetchError("; ".join(errors)))

   ########################################################################

   def fetch_state_vectors(self, lat, lon, radius_km):
      radius_nm = max(1, min(250, int(math.ceil(radius_km / 1.852))))
      return(self._convert(
                self._query(f"/point/{lat:.4f}/{lon:.4f}/{radius_nm}"),
                lat, lon, radius_km))

   ########################################################################

   def fetch_by_ident(self, ident, lat, lon):
      """
         use:  finds one aircraft anywhere by callsign, then tail number
         post: returns a list of zero or more state vectors
      """
      for kind in ("callsign", "reg"):
         found = self._convert(
                    self._query(f"/{kind}/{urllib.parse.quote(ident)}"),
                    lat, lon, None)
         if (found):
            return(found)
      return([])

   ########################################################################

   @staticmethod
   def _convert(aircraft, lat, lon, radius_km):
      out = []
      for ac in aircraft:
         if ((ac.get("lat") is None) or (ac.get("lon") is None)):
            continue
         alt = ac.get("alt_baro")
         gs  = ac.get("gs")
         vr  = ac.get("baro_rate", ac.get("geom_rate"))
                               # seen_pos: seconds since the position
         age = ac.get("seen_pos")
         s   = StateVector(
                  icao24        = (ac.get("hex") or "").lower(),
                  callsign      = (ac.get("flight") or "").strip(),
                  lat           = ac["lat"],
                  lon           = ac["lon"],
                  on_ground     = (alt == "ground"),
                  baro_altitude = (     alt * 0.3048
                                   if (isinstance(alt, (int, float)))
                                   else math.nan),
                  velocity      = math.nan if (gs is None) else gs * 0.514444,
                  heading       = ac.get("track", math.nan),
                  vertical_rate = math.nan if (vr is None) else vr * 0.00508,
                  squawk        = ac.get("squawk") or "",
                  type_code     = ac.get("t") or "",
                  registration  = ac.get("r") or "",
                  category      = ac.get("category") or "",
                  time_position = (     time.time() - float(age)
                                   if (isinstance(age, (int, float)))
                                   else time.time()))
         s.distance_km = haversine_km(lat, lon, s.lat, s.lon)
                               # no radius: a tracked flight, any distance
         if ((radius_km is not None) and (s.distance_km > radius_km)):
            continue
         s.bearing_deg = bearing_deg(lat, lon, s.lat, s.lon)
         out.append(s)
      return(out)

###########################################################################
###
### f l i g h t    i n f o    f e t c h e r s
###
###########################################################################

class AeroBudget:
   """
      name: AeroBudget
      use:  adds up what AeroAPI calls cost month by month in
            flightwall_aeroapi.json so a wall left running stays inside
            FlightAware's free allowance
      imp:  months are UTC months; a limit of 0 means no limit; the sum
            is an estimate from the list prices (AEROAPI_COST_*), so
            FlightAware's own usage page is the bill; a file from before
            dollars were kept has only "calls", each a $0.005 lookup
   """
   def __init__(self, dollars):
      self.dollars = dollars
      self.path    = data_path("flightwall_aeroapi.json")
      self.warned  = ""
      self.month   = ""
      self.calls   = 0
      self.spent   = 0.0
      try:
         with open(self.path, "r", encoding = "utf-8") as handle:
            saved = json.load(handle)
         self.month = str(saved["month"])
         self.calls = int(saved["calls"])
         self.spent = float(saved.get("spent",
                                      self.calls * AEROAPI_COST_FLIGHT))
      except (OSError, ValueError, KeyError, TypeError, AttributeError):
         pass

   ########################################################################

   def take(self, cost = AEROAPI_COST_FLIGHT):
      """
         post: returns True and adds cost (US dollars) to this month's
               spending when the month's limit allows it, else False
      """
      month = time.strftime("%Y-%m", time.gmtime())
      if (month != self.month):
         self.month = month
         self.calls = 0
         self.spent = 0.0
                               # the small allowance keeps 900 lookups
                               # at $0.005 inside $4.50 despite rounding
      if (self.dollars and (self.spent + cost > self.dollars + 1e-9)):
         if (self.warned != month):
            Log.line(f"AeroAPI: about ${self.spent:.2f} spent this "
                     f"month, the limit is ${self.dollars:.2f}; using "
                     f"the free route data until next month")
            self.warned = month
         return(False)
      self.calls += 1
      self.spent += cost
      try:
         with open(self.path, "w", encoding = "utf-8") as handle:
            json.dump({"month": self.month, "calls": self.calls,
                       "spent": round(self.spent, 4)}, handle)
      except OSError:
         pass
      return(True)

###########################################################################

class AeroAPIFetcher:
   """
      name: AeroAPIFetcher
      use:  adapters/AeroAPIFetcher: GET /flights/{ident} with x-apikey
      imp:  AeroAPI is billed per call while the firmware asks again
            for every aircraft on every fetch; answers are cached here,
            and calls stop for the month at the budget's limit
   """
   def __init__(self, key, ttl = 1800, budget = None):
      self.key    = key
      self.ttl    = ttl
      self.budget = budget
      self.cache  = TtlCache()
                               # callsigns being followed: their arrival
                               # times go stale, so they are asked again
                               # every 10 minutes (each time is billed)
      self.short  = set()

   ########################################################################

   def fetch_flight_info(self, state):
      ident     = state.callsign or state.registration
      hit, info = self.cache.get(ident)
      if (hit):
         return(info)
      if (self.budget and (not self.budget.take())):
         return(None)
      try:
         status, reply = http_json(
                            f"{AEROAPI_BASE_URL}/flights/"
                            f"{urllib.parse.quote(ident)}",
                            headers = {"x-apikey": self.key})
      except FetchError as error:
                               # one slow lookup must not sink the
                               # whole fetch; try again in a minute
         Log.line(f"AeroAPIFetcher: {error}")
         self.cache.put(ident, None, 60)
         return(None)
      info = None
      if ((status == 200) and reply and reply.get("flights")):
         info = self._parse(self._pick(reply["flights"],
                                       state.on_ground))
      else:
         Log.line(f"AeroAPIFetcher: HTTP {status} for flight {ident}")
      ttl = 600 if (ident in self.short) else self.ttl
      self.cache.put(ident, info, ttl if (info) else 600)
      return(info)

   ########################################################################

   def fetch_track(self, fa_flight_id):
      """
         use:  where a flight has been (flightmap fills the gaps in what
               it saw itself), GET /flights/{id}/track
         post: returns [(epoch, lat, lon, altitude ft)], oldest first;
               [] when there is none or the month's budget is spent
      """
      if ((not fa_flight_id) or
          (self.budget and (not self.budget.take(AEROAPI_COST_TRACK)))):
         return([])
      try:
         status, reply = http_json(
                            f"{AEROAPI_BASE_URL}/flights/"
                            f"{urllib.parse.quote(fa_flight_id)}/track",
                            headers = {"x-apikey": self.key})
      except FetchError as error:
         Log.line(f"AeroAPIFetcher: {error}")
         return([])
      if ((status != 200) or (not reply)):
         Log.line(f"AeroAPIFetcher: HTTP {status} for track "
                  f"{fa_flight_id}")
         return([])
      out = []
      for p in reply.get("positions") or []:
         try:
            when = datetime.datetime.fromisoformat(
                      p["timestamp"].replace("Z", "+00:00")).timestamp()
                               # AeroAPI altitudes are hundreds of feet
            out.append((when, float(p["latitude"]), float(p["longitude"]),
                        float(p.get("altitude") or 0) * 100.0))
         except (KeyError, TypeError, ValueError):
            continue
      out.sort()
      return(out)

   ########################################################################

   @staticmethod
   def _pick(flights, on_ground = False):
      """
         imp: the firmware takes flights[0], which can be tomorrow's
              departure (0% done, with tomorrow's times); prefer the one
              in the air now, or for a plane on the ground the latest
              one that has landed. AeroAPI lists the newest first
      """
      for f in flights:
         if (f.get("actual_off") and not f.get("actual_on")):
            return(f)
      if (on_ground):
         for f in flights:
            if (f.get("actual_on")):
               return(f)
      return(flights[0])

   ########################################################################

   @staticmethod
   def _parse(f):
      def airport(raw):
         raw = raw if (isinstance(raw, dict)) else {}
         return(AirportInfo(code_icao = raw.get("code_icao") or "",
                            code_iata = raw.get("code_iata") or ""))
      def when(text):
                               # AeroAPI times are ISO 8601 in UTC
         try:
            return(datetime.datetime.fromisoformat(
                      text.replace("Z", "+00:00")).timestamp())
         except (AttributeError, ValueError):
            return(0.0)
      progress = f.get("progress_percent")
      return(FlightInfo(
                fa_flight_id  = f.get("fa_flight_id") or "",
                ident         = f.get("ident") or "",
                ident_icao    = f.get("ident_icao") or "",
                ident_iata    = f.get("ident_iata") or "",
                operator_code = f.get("operator") or "",
                operator_icao = f.get("operator_icao") or "",
                operator_iata = f.get("operator_iata") or "",
                aircraft_code = f.get("aircraft_type") or "",
                origin        = airport(f.get("origin")),
                destination   = airport(f.get("destination")),
                progress      = (     float(progress)
                                 if (isinstance(progress, (int, float)))
                                 else math.nan),
                off_time      = when(f.get("actual_off") or
                                     f.get("estimated_off")),
                eta           = when(f.get("actual_on") or
                                     f.get("estimated_on") or
                                     f.get("scheduled_on"))))

###########################################################################

class AdsbdbFetcher:
   """
      name: AdsbdbFetcher
      use:  free, keyless stand-in for AeroAPI using adsbdb.com
   """
   def __init__(self):
      self.cache = TtlCache()

   ########################################################################

   def _get(self, path, key):
      hit, value = self.cache.get(key)
      if (hit):
         return(value)
      try:
         status, reply = http_json(ADSBDB_BASE_URL + path, timeout = 8)
      except FetchError as error:
         Log.line(f"AdsbdbFetcher: {error}")
         return(None)
      value = None
      if ((status == 200) and reply and
          isinstance(reply.get("response"), dict)):
         value = reply["response"]
      self.cache.put(key, value, 6 * 3600 if (value) else 3600)
      return(value)

   ########################################################################

   @staticmethod
   def _airport(raw):
      def number(v):
         return(float(v) if (isinstance(v, (int, float))) else math.nan)
      elev = number(raw.get("elevation"))
      return(AirportInfo(code_icao = raw.get("icao_code") or "",
                         code_iata = raw.get("iata_code") or "",
                         lat       = number(raw.get("latitude")),
                         lon       = number(raw.get("longitude")),
                         elev_ft   = 0.0 if (math.isnan(elev)) else elev))

   ########################################################################

   def callsign_for(self, flight_number):
      """
         use:  ICAO callsign for an airline flight number (UA1179 ->
               UAL1179), if adsbdb knows the route
      """
      route = self._get("/callsign/" + urllib.parse.quote(flight_number),
                        "r:" + flight_number)
      if (route and isinstance(route.get("flightroute"), dict)):
         return(route["flightroute"].get("callsign_icao") or "")
      return("")

   ########################################################################

   def fetch_flight_info(self, state):
      callsign = state.callsign
                               # a callsign that is just the tail number
                               # (private/GA) has no route to look up
      if ((not callsign) or
          (callsign.replace("-", "") ==
           state.registration.replace("-", ""))):
         return(None)
      route = self._get("/callsign/" + urllib.parse.quote(callsign),
                        "r:" + callsign)
      if ((not route) or (not isinstance(route.get("flightroute"),
                                         dict))):
         return(None)
      raw     = route["flightroute"]
      airline = raw.get("airline") or {}
      org     = raw.get("origin") or {}
      dst     = raw.get("destination") or {}
      info    = FlightInfo(
                   ident         = callsign,
                   ident_icao    = raw.get("callsign_icao") or callsign,
                   ident_iata    = raw.get("callsign_iata") or "",
                   operator_code = airline.get("icao") or "",
                   operator_icao = airline.get("icao") or "",
                   operator_iata = airline.get("iata") or "",
                   aircraft_code = state.type_code,
                   airline_display_name_full = airline.get("name") or "",
                   origin        = self._airport(org),
                   destination   = self._airport(dst))
      if ((not info.aircraft_code) and state.icao24):
         ac = self._get("/aircraft/" + state.icao24, "a:" + state.icao24)
         if (ac and isinstance(ac.get("aircraft"), dict)):
            info.aircraft_code = ac["aircraft"].get("icao_type") or ""
      return(info)

###########################################################################

class FlightWallFetcher:
   """
      name: FlightWallFetcher
      use:  adapters/FlightWallFetcher: display names from the CDN
   """
   def __init__(self):
      self.cache = TtlCache()

   ########################################################################

   def _get(self, kind, code):
      key        = f"{kind}:{code}"
      hit, value = self.cache.get(key)
      if (hit):
         return(value)
      try:
         status, reply = http_json(f"{FLIGHTWALL_CDN}/oss/lookup/{kind}/"
                                   f"{urllib.parse.quote(code)}.json",
                                   timeout = 8)
         value = reply if ((status == 200) and
                           isinstance(reply, dict)) else {}
         self.cache.put(key, value, 24 * 3600)
      except FetchError as error:
         Log.line(f"FlightWallFetcher: {error}", 1)
         value = {}
         self.cache.put(key, value, 300)
      return(value)

   ########################################################################

   def airline_name(self, icao):
      return(self._get("airline", icao).get("display_name_full") or "")

   ########################################################################

   def aircraft_name(self, code):
      return(self._get("aircraft", code).get("display_name_short") or "")

   ########################################################################

   def aircraft_full_name(self, code):
      return(self._get("aircraft", code).get("display_name_full") or "")

###########################################################################
###
### l o g o s
###
###########################################################################

LOGO_SIZE = 26
WALL_SIZE = (128, 72)
GREEN     = (40, 230, 70)
DIM_GREEN = (20, 80, 30)
RED       = (255, 95, 85)
DIM_RED   = (90, 32, 28)
LT_BLUE   = (128, 206, 255)
LT_GREEN  = (120, 240, 140)
LT_RED    = (255, 140, 130)
                               # the climb/descent arrows keep their own
                               # colour whatever colour the text is
ARROW_COLORS = {"\u2191": LT_GREEN,
                "\u2193": LT_RED}

def png_decode(data):
   """
      use:  minimal PNG reader so no imaging package is needed
      post: returns (width, height, rows of (r, g, b, a) tuples)
      imp:  handles every non-interlaced colour type and bit depth;
            raises ValueError for interlaced or damaged files
   """
   if (data[:8] != b"\x89PNG\r\n\x1a\n"):
      raise(ValueError("not a PNG"))
   pos    = 8
   idat   = []
   plte   = b""
   trns   = None
   header = None
   while (pos + 8 <= len(data)):
      length = struct.unpack(">I", data[pos:pos + 4])[0]
      kind   = data[pos + 4:pos + 8]
      body   = data[pos + 8:pos + 8 + length]
      pos   += 12 + length
      if (kind == b"IHDR"):
         header = struct.unpack(">IIBBBBB", body)
      elif (kind == b"PLTE"):
         plte = body
      elif (kind == b"tRNS"):
         trns = body
      elif (kind == b"IDAT"):
         idat.append(body)
      elif (kind == b"IEND"):
         break
   if (header is None):
      raise(ValueError("no IHDR"))
   width, height, depth, ctype, comp, filt, interlace = header
   if (interlace or (ctype not in (0, 2, 3, 4, 6)) or
       (depth not in (1, 2, 4, 8, 16))):
      raise(ValueError("unsupported PNG layout"))
   channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
   bits     = channels * depth
   bpp      = max(1, bits // 8)
   stride   = (width * bits + 7) // 8
   raw      = zlib.decompress(b"".join(idat))
   if (len(raw) < height * (stride + 1)):
      raise(ValueError("truncated PNG"))
   prev = bytearray(stride)
   rows = []
   for y in range(height):
      start = y * (stride + 1)
      ftype = raw[start]
      line  = bytearray(raw[start + 1:start + 1 + stride])
                               # undo the per-row filter
      for i in range(stride):
         a = line[i - bpp] if (i >= bpp) else 0
         b = prev[i]
         c = prev[i - bpp] if (i >= bpp) else 0
         if (ftype == 1):
            line[i] = (line[i] + a) & 255
         elif (ftype == 2):
            line[i] = (line[i] + b) & 255
         elif (ftype == 3):
            line[i] = (line[i] + ((a + b) >> 1)) & 255
         elif (ftype == 4):
            p  = a + b - c
            pa = abs(p - a)
            pb = abs(p - b)
            pc = abs(p - c)
            line[i] = (line[i] + (     a if ((pa <= pb) and (pa <= pc))
                                  else b if (pb <= pc)
                                  else c)) & 255
      prev = line
                               # split into samples, scaled to 0..255
      if (depth == 16):
         samples = [line[i] for i in range(0, stride, 2)]
      elif (depth == 8):
         samples = list(line)
      else:
         mask    = (1 << depth) - 1
         samples = [(line[i * depth // 8] >>
                     (8 - depth - (i * depth) % 8)) & mask
                    for i in range(width * channels)]
         if (ctype == 0):
            samples = [s * 255 // mask for s in samples]
      pixels = []
      for x in range(width):
         s = samples[x * channels:(x + 1) * channels]
         if (ctype == 3):
            idx   = s[0]
            rgb   = tuple(plte[idx * 3:idx * 3 + 3]) or (0, 0, 0)
            alpha = (     trns[idx] if (trns and (idx < len(trns)))
                     else 255)
            pixels.append(rgb + (alpha,))
         elif (ctype == 0):
            pixels.append((s[0], s[0], s[0], 255))
         elif (ctype == 4):
            pixels.append((s[0], s[0], s[0], s[1]))
         elif (ctype == 2):
            pixels.append((s[0], s[1], s[2], 255))
         else:
            pixels.append(tuple(s))
      rows.append(pixels)
   return(width, height, rows)

###########################################################################

def logo_pixels(width, height, rows, size = LOGO_SIZE):
   """
      use:  shrinks an image to size x size LEDs by averaging, on black
      post: rows of (r, g, b), or None where the LED would be (near) off
   """
   scale = max(width, height) / float(size)
   out   = []
   for ty in range(size):
      line = []
      for tx in range(size):
         x0 = int(tx * scale)
         x1 = max(x0 + 1, int((tx + 1) * scale))
         y0 = int(ty * scale)
         y1 = max(y0 + 1, int((ty + 1) * scale))
         r = g = b = n = 0
         for y in range(y0, min(y1, height)):
            for x in range(x0, min(x1, width)):
               pr, pg, pb, pa = rows[y][x]
               r += pr * pa
               g += pg * pa
               b += pb * pa
               n += 1
         if (n == 0):
            line.append(None)
            continue
         rgb = (r // (n * 255), g // (n * 255), b // (n * 255))
         line.append(rgb if (max(rgb) >= 24) else None)
      out.append(line)
   return(out)

###########################################################################

class LogoFetcher:
   """
      name: LogoFetcher
      use:  airline logos, from the "logos" folder beside the script or
            the logo_url templates (tried in order), decoded and shrunk
            for the panel
      post: get() returns {"leds": LOGO_SIZE square of LED colours,
            "image": (width, height, RGBA rows)} or None; the image is
            what the Sixel logo is drawn from
   """
   def __init__(self, url_templates, folder):
      self.url_templates = [u.strip() for u in url_templates.split(",")
                            if (u.strip())]
      self.folder        = folder
      self.cache         = TtlCache()
                               # template -> the stand-in picture the site
                               # sends for an airline it has no logo for
      self.stand_ins     = {}

   ########################################################################

   @staticmethod
   def _get(template, iata, icao):
      """
         post: the picture's bytes, or None when the site has none
               (HTTP error); network failures raise OSError
      """
      url     = template.replace("{iata}", iata).replace("{icao}", icao)
      request = urllib.request.Request(url, headers = {
                   "User-Agent": USER_AGENT})
      try:
         with urllib.request.urlopen(request, timeout = 8) as reply:
            return(reply.read())
      except urllib.error.HTTPError:
         return(None)

   ########################################################################

   def _stand_in(self, template):
      """
         post: the picture the site sends for an airline it doesn't
               know, or None if it answers those with an error
         imp:  images.kiwi.com sends a generic plane rather than a 404,
               which would hide the craft silhouette; asked once per
               template, with codes no airline uses
      """
      if (template not in self.stand_ins):
         try:
            self.stand_ins[template] = self._get(template, "9Z", "9ZZ")
         except (urllib.error.URLError, OSError):
            return(None)
      return(self.stand_ins[template])

   ########################################################################

   def _download(self, iata, icao):
      """
         post: returns (PNG bytes or None, ok); ok is False when the
               network failed rather than the logo being missing; the
               site's stand-in picture for unknown airlines counts as
               missing
      """
      for template in self.url_templates:
         if ((("{iata}" in template) and (not iata)) or
             (("{icao}" in template) and (not icao))):
            continue
         try:
            data = self._get(template, iata, icao)
            if (data and (data == self._stand_in(template))):
               data = None
         except (urllib.error.URLError, OSError) as error:
            Log.line(f"LogoFetcher: {error}")
            return(None, False)
         if (data):
            return(data, True)
      return(None, True)

   ########################################################################

   def get(self, info):
      icao = info.operator_icao.upper()
      iata = info.operator_iata.upper()
      key  = icao or iata
      if (not key):
         return(None)
      hit, value = self.cache.get(key)
      if (hit):
         return(value)
      data = None
      ok   = True
      for code in (icao, iata):
         path = os.path.join(self.folder, code + ".png")
         if (code and os.path.isfile(path)):
            with open(path, "rb") as handle:
               data = handle.read()
            break
      if (data is None):
         data, ok = self._download(iata, icao)
      value = None
      if (data):
         try:
            image = png_decode(data)
            value = {"leds" : logo_pixels(*image),
                     "image": image,
                     "key"  : key}
         except (ValueError, zlib.error, struct.error,
                 IndexError) as error:
            Log.line(f"LogoFetcher: {key}: {error}")
      self.cache.put(key, value, (     7 * 86400 if (value)
                                  else 86400     if (ok)
                                  else 300))
      return(value)

###########################################################################

def demo_logo(color, style, size = LOGO_SIZE):
   """
      use:  invented logo art for demo mode (no real airline's logo),
            drawn at size x size from shapes in a 0..1 square
      post: rows of (r, g, b) or None
   """
   art = Matrix(size, size)
   for y in range(size):
      for x in range(size):
         u = (x + 0.5) / size
         v = (y + 0.5) / size
         if (style == 0):
                               # tail fin on a white rounded tile
            cx = max(0.0, abs(u - 0.5) - 0.32)
            cy = max(0.0, abs(v - 0.5) - 0.32)
            if (math.hypot(cx, cy) <= 0.16):
               art.pixel(x, y, (255, 255, 255))
            left  = 0.24 + (0.86 - v) * 0.50
            right = 0.46 + (0.86 - v) * 0.60
            if ((0.16 <= v <= 0.86) and (left <= u <= right)):
               art.pixel(x, y, color)
            mid = 0.40 + (0.86 - v) * 0.55
            if ((0.30 <= v <= 0.58) and (abs(u - mid) <= 0.045)):
               art.pixel(x, y, (250, 180, 20))
         else:
                               # disc with three light arcs
            r = math.hypot(u - 0.5, v - 0.5)
            if (r <= 0.5):
               art.pixel(x, y, color)
               for arc in (0.25, 0.37, 0.49):
                  if ((abs(math.hypot(u - 0.5, v - 0.73) - arc) < 0.035)
                      and (v < 0.58)):
                     art.pixel(x, y, (230, 245, 245))
   return(art.pixels)

###########################################################################

def demo_logo_set(color, style):
   """
      post: the demo logo in the form LogoFetcher.get() gives
   """
   big   = demo_logo(color, style, 128)
   image = (128, 128, [[(c + (255,)) if (c) else (0, 0, 0, 0)
                        for c in row] for row in big])
   return({"leds" : demo_logo(color, style),
           "image": image,
           "key"  : f"demo{color}{style}"})

###########################################################################
###
### s i l h o u e t t e s
###
###########################################################################

SILHOUETTE_GREY = (150, 150, 156)
                               # 26x26 grey outlines for flights without a
                               # logo: each row is 7 hex digits, the top
                               # 26 bits of 28, leftmost LED first. Fixed
                               # wing craft fly to the upper right, the
                               # helicopter to the right
SILHOUETTES = {
   "airliner":
      "00000000000000000000000000000000000000018000007801c00f001f81f00"
      "0ff3e0003ffc0001ff800003f000003f000007f80000ff80021f38003fe3c00"
      "1fc3c000781c000780e000180e00018060000c000000000000000000",
   "bizjet":
      "00000000000000000000000000000000000000018000003800000f000e01e00"
      "0f83e0007f7c0001ff800007f000013e00003ff00007ff00023f780039f3800"
      "1ffb8000f71c000331c000380c00018000000c000000000000000000",
   "turboprop":
      "0000000000000000000000300000039000003d800001fc30000fef000079e00"
      "003fe00001fc00000fa00001fb00003ff80007dfc018f8f001df07800fe03c0"
      "07c01e007800e007c000000e00000060000000000000000000000000",
   "light":
      "00000000000000008000001c000001e060000f03000078780003cfc0001ff40"
      "000fe000007c00000fc00001fe00003ef00007c7800c783c00ef01e007c00f0"
      "038006003c000000e000000600000000000000000000000000000000",
   "helicopter":
      "000000000000000000000000000000000000000000000000001fffc003fffc0"
      "00010000c03c000c0ff000dfff800ffff8003fff80000ff000007e000004200"
      "0004200001ffc0000000000000000000000000000000000000000000",
   "glider":
      "0000000000000000000000700000038000001c000000e000000706000038e00"
      "001fc00000f8000007800000f800001dc000038e00007070008e03800dc01c0"
      "07800e00700060038002000c00000000000000000000000000000000",
   "balloon":
      "00000000000000000000000000000000000003f000007f80000ffc0001ffe00"
      "01ffe0001ffe0001ffe0000ffc0000ffc00007f800003f000001e0000008000"
      "0000000001e000001e000000c0000000000000000000000000000000",
   "drone":
      "0000000000000000000000000000000000003807000440880040008004c0c80"
      "02c0d000021000001e000001e000001e000001e000002100002c0d0004c0c80"
      "04002800440880038070000000000000000000000000000000000000"
   }
                               # ICAO type designators, for when the
                               # category doesn't say (or the source has
                               # none); anything else falls back on it
CRAFT_TYPES = {
   "helicopter": "R22 R44 R66 EC20 EC25 EC30 EC35 EC45 EC55 EC75 H160 "
                 "AS32 AS50 AS55 AS65 A109 A119 A139 A169 A189 B06 B06T "
                 "B212 B222 B230 B407 B412 B427 B429 B430 B505 S76 S92 "
                 "H60 UH1 H500 MD52 MD60 EXPL AW09 BK17 S300 S330 HUCO "
                 "H47 H64 V22",
   "bizjet"    : "C25A C25B C25C C25M C500 C501 C510 C525 C526 C550 C551 "
                 "C560 C56X C650 C680 C68A C700 C750 CL30 CL35 CL60 GL5T "
                 "GL7T GLEX GLF2 GLF3 GLF4 GLF5 GLF6 GALX ASTR LJ35 LJ40 "
                 "LJ45 LJ55 LJ60 LJ70 LJ75 F2TH F900 FA10 FA20 FA50 FA6X "
                 "FA7X FA8X E50P E55P E545 E550 PRM1 HDJT H25A H25B H25C "
                 "SF50 PC24 EA50 BE40",
   "turboprop" : "AT43 AT45 AT46 AT72 AT75 AT76 DH8A DH8B DH8C DH8D DHC6 "
                 "DHC7 SF34 SW3 SW4 B190 BE20 BE30 BE9L BE99 BE10 C208 "
                 "C425 C441 PC12 PC6T TBM7 TBM8 TBM9 JS31 JS32 JS41 D328 "
                 "F27 F50 E110 E120 L410 P180 KODI AN24 AN26 C130 C30J "
                 "M600 P46T PAY1 PAY2 PAY3 PAY4 SH36 CN35 C295",
   "light"     : "C120 C140 C150 C152 C170 C172 C175 C177 C180 C182 C185 "
                 "C195 C205 C206 C207 C210 C310 C337 C340 C414 C421 P28A "
                 "P28B P28R P28T P32R P32T PA11 PA12 PA18 PA20 PA22 PA24 "
                 "PA30 PA31 PA34 PA44 PA46 PA60 SR20 SR22 S22T DA20 DA40 "
                 "DA42 DA62 BE23 BE24 BE33 BE35 BE36 BE55 BE58 BE76 M20P "
                 "M20T J3 AA1 AA5 RV4 RV6 RV7 RV8 RV10 RV12 CH7A AC11 "
                 "BL8 GA8 T206 T210 C72R TOBA",
   "glider"    : "GLID",
   "balloon"   : "BALL",
   "drone"     : "UAV"}
CRAFT_BY_TYPE = {code: kind for kind, codes in CRAFT_TYPES.items()
                 for code in codes.split()}
                               # ADS-B emitter categories: A1 light, A2
                               # small (15,500-75,000 lb), A3-A5 large to
                               # heavy, A6 high performance, A7 rotorcraft,
                               # B1 glider, B2 lighter than air, B4
                               # ultralight, B6 unmanned
CRAFT_BY_CATEGORY = {"A1": "light",     "A2": "bizjet",
                     "A3": "airliner",  "A4": "airliner",
                     "A5": "airliner",  "A6": "bizjet",
                     "A7": "helicopter", "B1": "glider",
                     "B2": "balloon",   "B4": "light",
                     "B6": "drone"}

def craft_kind(type_code, category):
   """
      post: "airliner", "bizjet", "turboprop", "light", "helicopter",
            "glider", "balloon", "drone", or "" when not known
      imp:  the type designator decides first (it tells a turboprop from
            a jet, which the category can't); airline jets not listed
            are recognised by their makers' prefixes
   """
   code = (type_code or "").upper()
   if (code in CRAFT_BY_TYPE):
      return(CRAFT_BY_TYPE[code])
   if (re.match(r"^(A3[0-9]{2}|A[123][19]N|A20N|B7[0-9]{2}|B3[789]M|"
                r"B3XM|E1[79][05]|E75[LS]|E29[05]|CRJ[1-9X]|BCS[13]|"
                r"MD[89][0-9]|MD11|DC10|A124|A225|IL96|SU95|C919|A388)$",
                code)):
      return("airliner")
   return(CRAFT_BY_CATEGORY.get((category or "").upper(), ""))

###########################################################################

def silhouette(kind):
   """
      post: LOGO_SIZE rows of SILHOUETTE_GREY or None, or None when there
            is no outline for kind
   """
   bits = SILHOUETTES.get(kind)
   if (not bits):
      return(None)
   rows = []
   for y in range(LOGO_SIZE):
      value = int(bits[y * 7:y * 7 + 7], 16)
      rows.append([SILHOUETTE_GREY if ((value >> (27 - x)) & 1) else None
                   for x in range(LOGO_SIZE)])
   return(rows)

###########################################################################
###
### p i c t u r e s
###
###########################################################################

def scale_image(width, height, rows, box_w, box_h, scale = 1.0):
   """
      use:  fits an RGBA image into a box_w x box_h box (centred),
            bilinear when growing, box-averaged when shrinking, and
            composites it on black
      post: rows of (r, g, b) or None (transparent / unlit)
      usage: scale is the panel brightness, 0..1
   """
   fit  = min(box_w / float(width), box_h / float(height))
   tw   = max(1, int(round(width * fit)))
   th   = max(1, int(round(height * fit)))
   ox   = (box_w - tw) // 2
   oy   = (box_h - th) // 2
   out  = [[None] * box_w for row in range(box_h)]
   grow = (fit >= 1.0)
   for ty in range(th):
      for tx in range(tw):
         if (grow):
                               # bilinear: the 4 nearest source pixels
            sx = min(width - 1.0, max(0.0, (tx + 0.5) / fit - 0.5))
            sy = min(height - 1.0, max(0.0, (ty + 0.5) / fit - 0.5))
            x0 = int(sx)
            y0 = int(sy)
            x1 = min(width - 1, x0 + 1)
            y1 = min(height - 1, y0 + 1)
            fx = sx - x0
            fy = sy - y0
            taps = ((x0, y0, (1 - fx) * (1 - fy)), (x1, y0, fx * (1 - fy)),
                    (x0, y1, (1 - fx) * fy),       (x1, y1, fx * fy))
         else:
            x0 = int(tx / fit)
            x1 = max(x0 + 1, int((tx + 1) / fit))
            y0 = int(ty / fit)
            y1 = max(y0 + 1, int((ty + 1) / fit))
            n  = float((x1 - x0) * (y1 - y0))
            taps = [(x, y, 1.0 / n) for y in range(y0, min(y1, height))
                                    for x in range(x0, min(x1, width))]
         r = g = b = a = 0.0
         for x, y, w in taps:
            pr, pg, pb, pa = rows[y][x]
            k  = w * pa / 255.0
            r += pr * k
            g += pg * k
            b += pb * k
            a += w * pa
         if (a < 64):
            continue
         out[oy + ty][ox + tx] = (int(r * scale), int(g * scale),
                                  int(b * scale))
   return(out)

###########################################################################
###
### d e m o
###
###########################################################################

                               # callsign, airline ICAO, IATA, name, type,
                               # type name, origin, destination, colour,
                               # logo style, what the flight is doing
DEMO = [
   ("UAL1179", "UAL", "UA", "United", "B38M", "737 MAX 8",
    ("KEWR", "EWR", 40.69, -74.17, 18), ("KDEN", "DEN", 39.86, -104.67,
                                         5434),
    (40, 60, 170), 0, "cruise"),
   ("DAL402",  "DAL", "DL", "Delta", "B739", "737-900",
    ("KATL", "ATL", 33.64, -84.43, 1026), ("KBOS", "BOS", 42.36, -71.01,
                                           20),
    (0, 120, 120), 1, "approach"),
   ("SWA2145", "SWA", "WN", "Southwest", "B737", "737-700",
    ("KMDW", "MDW", 41.79, -87.75, 620), ("KPIT", "PIT", 40.49, -80.23,
                                          1203),
    (200, 90, 20), 1, "landing"),
   ("ASA331",  "ASA", "AS", "Alaska", "A320", "A320",
    ("KSEA", "SEA", 47.45, -122.31, 433), ("KSFO", "SFO", 37.62, -122.38,
                                           13),
    (20, 110, 60), 0, "landed"),
   ("UAL2291", "UAL", "UA", "United", "A320", "A320",
    ("KPIT", "PIT", 40.49, -80.23, 1203), ("KORD", "ORD", 41.97, -87.91,
                                           672),
    (40, 60, 170), 0, "departing"),
   ("JBU717",  "JBU", "B6", "JetBlue", "A320", "A320",
    ("KPIT", "PIT", 40.49, -80.23, 1203), ("KBOS", "BOS", 42.36, -71.01,
                                           20),
    (30, 60, 140), 1, "origin"),
   ("N512GA",  "",    "",   "", "GLF5", "G550", None, None, None, 0,
    "cruise")]

DEMO_TYPES = {"B38M": "Boeing 737 MAX 8", "B739": "Boeing 737-900",
              "B737": "Boeing 737-700",   "A320": "Airbus A320",
              "GLF5": "Gulfstream G550"}

DEMO_PLACES = ["Over Davenport, IA", "Over Moon Twp, PA",
               "Near Erie, PA", "Over Mansfield, OH", "Over Peoria, IL"]

class DemoPlaces:
   """
      name: DemoPlaces
      use:  made-up "Over <town>" text for demo mode
   """
   @staticmethod
   def describe(lat, lon):
      return(DEMO_PLACES[int(abs(lat * 7 + lon * 3)) % len(DEMO_PLACES)])

###########################################################################

class DemoFetcher:
   """
      name: DemoFetcher
      use:  made-up flights in every phase (cruise, departing,
            approaching, landing, landed) for trying the display with no
            network; serves as state vector and flight info fetcher
   """
   def _state(self, row, lat, lon):
      org   = row[6]
      dst   = row[7]
      phase = row[10]
      s     = StateVector(callsign      = row[0],
                          icao24        = "d" + row[0][-5:].lower(),
                          type_code     = row[4],
                          registration  = "" if (org) else row[0])
      s.time_position = time.time()
      if (org is None):
         s.lat = lat + 0.03
         s.lon = (lon - 0.04 + 246.0 * self.flown() / 1000.0 /
                  (111.32 * math.cos(math.radians(lat))))
         s.baro_altitude, s.velocity = 12497.0, 246.0
         s.heading, s.vertical_rate = 92.0, 0.0
      else:
                               # distance along the route by phase
         total = haversine_km(org[2], org[3], dst[2], dst[3])
         along = {"origin"   : 0.0,
                  "cruise"   : 0.48 * total,
                  "departing": 18.0,
                  "approach" : total - 45.0,
                  "landing"  : total - 7.0,
                  "landed"   : total}[phase]
         speed = {"cruise": 230.0, "departing": 149.0, "approach": 128.6,
                  "landing": 73.0}.get(phase, 0.0)
                               # flying on as time passes (so the map has
                               # something to animate), back to the start
                               # every 10 minutes; a landing plane stops
                               # short of the runway
         along = min(along + speed * self.flown() / 1000.0,
                     total - (1.0 if (phase == "landing") else 4.0)
                     if (speed) else along)
         f     = along / total
         s.lat = org[2] + (dst[2] - org[2]) * f
         s.lon = org[3] + (dst[3] - org[3]) * f
         s.heading = (     bearing_deg(s.lat, s.lon, dst[2], dst[3])
                      if (phase != "landed")
                      else 130.0)
         s.baro_altitude, s.velocity, s.vertical_rate = {
            "cruise"   : (10972.8, 230.0, 0.0),
            "departing": (2560.0,  149.0, 11.7),
            "approach" : (1981.0,  128.6, -6.1),
            "landing"  : (dst[4] * 0.3048 + 335.0, 73.0, -3.6),
            "landed"   : (dst[4] * 0.3048, 9.3, 0.0),
            "origin"   : (org[4] * 0.3048, 4.1, 0.0)}[phase]
         s.on_ground = (phase in ("landed", "origin"))
      s.distance_km = haversine_km(lat, lon, s.lat, s.lon)
      s.bearing_deg = bearing_deg(lat, lon, s.lat, s.lon)
      return(s)

   ########################################################################

   start = time.time()

   @classmethod
   def flown(cls):
      """
         post: seconds the demo planes have flown on, 0..600
      """
      return((time.time() - cls.start) % 600.0)

   ########################################################################

   def fetch_state_vectors(self, lat, lon, radius_km):
      return([self._state(row, lat, lon) for row in DEMO])

   ########################################################################

   def fetch_by_ident(self, ident, lat, lon):
      return([self._state(row, lat, lon) for row in DEMO
              if (ident == row[0])])

   ########################################################################

   def callsign_for(self, flight_number):
      for row in DEMO:
         if (row[2] and (flight_number == row[2] + row[0][3:])):
            return(row[0])
      return("")

   ########################################################################

   def fetch_flight_info(self, state):
      for row in DEMO:
         if ((row[0] == state.callsign) and row[1]):
            org, dst = row[6], row[7]
            ap = lambda a: AirportInfo(a[0], a[1], a[2], a[3], a[4])
            flown = {"cruise": 120, "departing": 6, "approach": 130,
                     "landing": 75, "landed": 140, "origin": 0}[row[10]]
            info = FlightInfo(
                      ident = row[0], ident_icao = row[0],
                      ident_iata = row[2] + row[0][3:],
                      operator_code = row[1], operator_icao = row[1],
                      operator_iata = row[2], aircraft_code = row[4],
                      airline_display_name_full   = row[3],
                      aircraft_display_name_short = row[5],
                      aircraft_display_name_full  = DEMO_TYPES.get(row[4],
                                                                   ""),
                      origin      = ap(org),
                      destination = ap(dst),
                      off_time    = (     time.time() - flown * 60
                                     if (flown)
                                     else 0.0),
                      eta         = (     time.time() - 4 * 60
                                     if (row[10] == "landed")
                                     else 0.0))
            FlightDataFetcher.apply_logo(info, demo_logo_set(row[8],
                                                             row[9]))
            return(info)
      return(None)

###########################################################################
###
### o r c h e s t r a t i o n
###
###########################################################################

class FlightDataFetcher:
   """
      name: FlightDataFetcher
      use:  core/FlightDataFetcher: state vectors -> flight info ->
            display names
   """
   def __init__(self, states, flights, cdn, settings, logos = None,
                resolver = None, places = None, airports = None,
                backup = None, finder = None):
      self.states   = states
                               # finds a followed flight anywhere (the
                               # ADS-B feed: OpenSky would have to
                               # download the whole world for it)
      self.finder   = finder or states
      self.flights  = flights
                               # AeroAPI, asked only when the free route
                               # data has no route or one that doesn't
                               # fit; the free data's routes are checked
      self.backup   = backup
      self.check    = isinstance(flights, AdsbdbFetcher)
      self.cdn      = cdn
      self.settings = settings
      self.logos    = logos
      self.resolver = resolver
      self.places   = places
      self.airports = airports
                               # times seen happen: flight key ->
                               # {"off", "on", "ground", "seen"}
      self.history  = {}

   ########################################################################

   def fetch_flights(self, progress = None):
      """
         usage: progress(states, flights), when given, is called with
               the planes as soon as their positions are in (the ones
               not looked up yet with just their callsign), then every
               couple of seconds while routes and names are looked up,
               which the first time round can take a while for many
               planes (flightmap shows them meanwhile)
         post: returns (state vectors, enriched flights) nearest first
      """
      st     = self.settings
      states = self.states.fetch_state_vectors(st["lat"], st["lon"],
                                               st["radius_km"])
      states.sort(key = lambda s: s.distance_km)
      todo    = [s for s in states if (s.callsign)]
      flights = []
      def report(done):
         progress(states,
                  flights + [FlightInfo(ident = s.callsign,
                                        aircraft_code = s.type_code,
                                        state = s) for s in todo[done:]])
      if (progress):
         report(0)
      said = time.time()
      for n, s in enumerate(todo):
         info = self.route_for(s)
         if ((info is None) and st["show_unidentified"]):
            info = FlightInfo(ident = s.callsign,
                              aircraft_code = s.type_code)
         if (info is not None):
            flights.append(self._enrich(info, s))
         if (progress and (time.time() - said >= 2.0) and
             (n + 1 < len(todo))):
            report(n + 1)
            said = time.time()
      return(states, flights)

   ########################################################################

   def fetch_tracked(self, idents):
      """
         use:  looks up each followed flight wherever it is
         post: returns (state vectors, flights), every flight marked
               with the ident it is followed by; a flight that is not
               airborne or not found comes back with missing = True
      """
      st      = self.settings
      states  = []
      flights = []
      for ident in idents:
         found = self.finder.fetch_by_ident(ident, st["lat"], st["lon"])
         if ((not found) and self.resolver and
             re.match(r"^[A-Z0-9]{2}[0-9]{1,4}[A-Z]?$", ident)):
                               # an airline flight number such as UA1179:
                               # look for its ICAO callsign (UAL1179)
            callsign = self.resolver.callsign_for(ident)
            if (callsign and (callsign != ident)):
               found = self.finder.fetch_by_ident(callsign, st["lat"],
                                                  st["lon"])
         if (not found):
            flights.append(FlightInfo(ident = ident, missing = True,
                                      followed = ident))
            continue
         s = found[0]
         states.append(s)
         for aero in (self.flights, self.backup):
            if (isinstance(aero, AeroAPIFetcher) and s.callsign):
               aero.short.add(s.callsign)
         info = None
         if (s.callsign):
            info = self.route_for(s)
         if (info is None):
            info = FlightInfo(ident = s.callsign or s.registration or ident,
                              aircraft_code = s.type_code)
         info          = self._enrich(info, s)
         info.followed = ident
         flights.append(info)
      return(states, flights)

   ########################################################################

   def route_for(self, s):
      """
         use:  the flight's route from the free route data when it fits
               where the plane is; otherwise from AeroAPI when a key is
               set; otherwise the flight is shown without a route
         post: returns a FlightInfo, or None when nothing is known
         imp:  adsbdb looks routes up by callsign alone and keeps old
               routes for re-used flight numbers (cargo flights
               especially: ATN3310 still listed as ILN>SFO while it
               flew ABE>AFW)
      """
      info = self.flights.fetch_flight_info(s)
      if (info is None):
                               # airline callsigns only (ATN3310); a tail
                               # number has no route to look up
         if (self.backup and
             re.match(r"^[A-Z]{3}[0-9]{1,4}[A-Z]{0,2}$", s.callsign)):
            info = self.backup.fetch_flight_info(s)
         return(info)
      if ((not self.check) or self.plausible(info, s)):
         return(info)
      org = info.origin.code_icao or info.origin.code_iata
      dst = info.destination.code_icao or info.destination.code_iata
      Log.line(f"{s.callsign}: route {org}>{dst} doesn't fit where the "
               f"plane is" + ("; asking AeroAPI" if (self.backup) else ""))
      if (self.backup):
         better = self.backup.fetch_flight_info(s)
         if (better):
            return(better)
      info.origin      = AirportInfo()
      info.destination = AirportInfo()
      return(info)

   ########################################################################

   @staticmethod
   def plausible(info, s):
      """
         use:  sanity check of a route against the plane's position
         post: returns False when the plane is well off the line between
               the airports, behind its origin, past its destination,
               heading away from the destination, or on the ground at
               neither airport; True when it fits or can't be judged
      """
      org = info.origin
      dst = info.destination
      if (math.isnan(org.lat) or math.isnan(dst.lat) or math.isnan(s.lat)):
         return(True)
      direct = haversine_km(org.lat, org.lon, dst.lat, dst.lon)
      done   = haversine_km(org.lat, org.lon, s.lat, s.lon)
      left   = haversine_km(s.lat, s.lon, dst.lat, dst.lon)
      if (s.on_ground):
         return(min(done, left) <= 10.0)
                               # airways, weather and vectoring add some
                               # distance, but not this much
      if (done + left - direct > max(150.0, 0.15 * direct)):
         return(False)
                               # behind the origin or beyond the
                               # destination (75 km allows for departure
                               # turns and approach patterns)
      if ((left > direct + 75.0) or (done > direct + 75.0)):
         return(False)
                               # the right line but the wrong way: the
                               # return leg under the same callsign
      if ((done > 50.0) and (left > 150.0) and
          (not math.isnan(s.heading))):
         to_dst = bearing_deg(s.lat, s.lon, dst.lat, dst.lon)
         if (abs((s.heading - to_dst + 180.0) % 360.0 - 180.0) > 120.0):
            return(False)
      return(True)

   ########################################################################

   @staticmethod
   def apply_logo(info, logo):
      """
         use:  stores a LogoFetcher.get() result on the flight
      """
      if (logo):
         info.logo       = logo["leds"]
         info.logo_image = logo["image"]
         info.logo_key   = logo["key"]

   ########################################################################

   def _enrich(self, info, s):
      """
         use:  attaches the position, display names, logo and progress
      """
      info.state = s
      if (self.cdn):
         if (info.operator_icao):
            name = self.cdn.airline_name(info.operator_icao)
            if (name):
               info.airline_display_name_full = name
         if (info.aircraft_code):
            name = self.cdn.aircraft_name(info.aircraft_code)
            if (name):
               info.aircraft_display_name_short = name
            name = self.cdn.aircraft_full_name(info.aircraft_code)
            if (name):
               info.aircraft_display_name_full = name
      if (self.logos and (info.logo is None)):
         self.apply_logo(info, self.logos.get(info))
      if ((info.logo is None) and self.settings.get("show_logo") and
          (self.settings.get("layout") == "wall")):
                               # no logo: a grey outline of the kind of
                               # craft, if that is known
         info.logo = silhouette(craft_kind(info.aircraft_code or
                                           s.type_code, s.category))
      if (self.airports):
                               # AeroAPI gives codes only; positions and
                               # elevations come from OurAirports
         for ap in (info.origin, info.destination):
            if (math.isnan(ap.lat) and ap.code_icao):
               found = self.airports.icao(ap.code_icao)
               if (found):
                  ap.lat     = found["lat"]
                  ap.lon     = found["lon"]
                  ap.elev_ft = found["elev"]
      if (self.places and (not math.isnan(s.lat))):
         info.where = self.places.describe(s.lat, s.lon)
      self._progress(info)
      self._remember(info)
      return(info)

   ########################################################################

   def _remember(self, info):
      """
         use:  keeps takeoff and landing times the route data doesn't
               give: a takeoff is seen when a plane last seen on the
               ground is now in the air; a landing when
               a plane last seen in the air is now on the ground near
               its destination; the last arrival estimate made in the
               air is kept too
         post: fills info.off_time / info.eta from what was seen when
               the source gave none
         imp:  times seen are within one fetch interval of the event
      """
      s   = info.state
      org = info.origin
      dst = info.destination
      if ((not (org.code_icao or org.code_iata)) or math.isnan(s.lat)):
         return
      key  = (info.ident, org.code_icao, dst.code_icao)
      now  = time.time()
      seen = self.history.get(key)
      if ((seen is None) or (now - seen["seen"] > 12 * 3600)):
         seen = {"off": 0.0, "on": 0.0, "ground": None}
      near_dst = ((not math.isnan(dst.lat)) and
                  (haversine_km(s.lat, s.lon, dst.lat, dst.lon) <= 8))
                               # ground: True / False as last seen, None
                               # when not seen before
      if (s.on_ground):
         if (near_dst and (seen["ground"] is False) and (not seen["on"])):
            seen["on"] = now
      else:
         if ((seen["ground"] is True) and (not seen["off"])):
            seen["off"] = now
         if (info.eta):
                               # the latest estimate, until it lands
            seen["eta"] = info.eta
      seen["ground"] = s.on_ground
      seen["seen"]   = now
      self.history[key] = seen
      if (not info.off_time):
         info.off_time = seen["off"]
      if (not info.eta):
         info.eta = (     seen["on"]           if (seen["on"])
                     else seen.get("eta", 0.0) if (s.on_ground and near_dst)
                     else 0.0)
      if (len(self.history) > 2000):
                               # forget flights not seen for 12 hours
         self.history = {k: v for k, v in self.history.items()
                         if (now - v["seen"] <= 12 * 3600)}

   ########################################################################

   @staticmethod
   def _progress(info):
      """
         post: fills progress and eta from the airports' positions when
               the source (adsbdb) gave them; AeroAPI's own values stay,
               except that a plane on the ground at its destination is
               100% done and one at its origin 0%, whatever the source
               says (so the bar agrees with "Landed at" / "At")
      """
      s   = info.state
      org = info.origin
      dst = info.destination
      if (math.isnan(org.lat) or math.isnan(dst.lat) or math.isnan(s.lat)):
         return
      done = haversine_km(org.lat, org.lon, s.lat, s.lon)
      left = haversine_km(s.lat, s.lon, dst.lat, dst.lon)
      if (done + left <= 0):
         return
      if (s.on_ground and (left <= 8)):
         info.progress = 100.0
      elif (s.on_ground and (done <= 8)):
         info.progress = 0.0
      elif (math.isnan(info.progress)):
         info.progress = 100.0 * done / (done + left)
      if ((not info.eta) and (not s.on_ground) and
          (not math.isnan(s.velocity)) and (s.velocity > 25)):
         info.eta = time.time() + left * 1000.0 / s.velocity

###########################################################################
###
### m a t r i x
###
###########################################################################

class Matrix:
   """
      name: Matrix
      use:  frame buffer with the few Adafruit GFX calls the firmware
            uses: fillScreen, drawRect, setCursor + write (classic font)
   """
   def __init__(self, width, height):
      self.width  = width
      self.height = height
      self.pixels = [[None] * width for row in range(height)]

   ########################################################################

   def fill_screen(self):
      for row in self.pixels:
         row[:] = [None] * self.width

   ########################################################################

   def pixel(self, x, y, color):
      if ((0 <= x < self.width) and (0 <= y < self.height)):
         self.pixels[y][x] = color

   ########################################################################

   def draw_rect(self, x, y, w, h, color):
      for i in range(x, x + w):
         self.pixel(i, y, color)
         self.pixel(i, y + h - 1, color)
      for j in range(y, y + h):
         self.pixel(x, j, color)
         self.pixel(x + w - 1, j, color)

   ########################################################################

   def draw_text(self, x, y, text, color):
      """
         imp: 5x7 glyph plus one blank column = 6 px per character;
              text wrap is off, so anything past the edge is clipped;
              the up/down arrows are drawn in ARROW_COLORS
      """
      for ch in text:
         ink = ARROW_COLORS.get(ch, color)
         code = ord(ch)
         if (ch in FONT_EXTRA):
            glyph = FONT_EXTRA[ch]
         else:
            if (not (32 <= code <= 126)):
               code = ord("?")
            glyph = FONT_5X7[(code - 32) * 5:(code - 32) * 5 + 5]
         for col, bits in enumerate(glyph):
            for row in range(8):
               if ((bits >> row) & 1):
                  self.pixel(x + col, y + row, ink)
         x += 6

   ########################################################################

   def draw_tiny(self, x, y, text, color):
      """
         use:  3x5 font for the takeoff/landing times beside the bar
         usage: digits, ":" and "-" only
      """
      for ch in text:
         if (ch == ":"):
            self.pixel(x, y + 1, color)
            self.pixel(x, y + 3, color)
            x += 2
            continue
         bits = TINY_3X5.get(ch)
         if (bits):
            for row in range(5):
               for col in range(3):
                  if (bits[row * 3 + col] == "1"):
                     self.pixel(x + col, y + row, color)
         x += 4

   ########################################################################

   @staticmethod
   def tiny_width(text):
      return(sum(2 if (ch == ":") else 4 for ch in text) - 1)

   ########################################################################

   def draw_image(self, x, y, rows):
      """
         usage: rows of (r, g, b) or None (unlit), as logo_pixels gives
      """
      for j, line in enumerate(rows):
         for i, color in enumerate(line):
            if (color is not None):
               self.pixel(x + i, y + j, color)

   ########################################################################

   def key(self):
      return(tuple(tuple(row) for row in self.pixels))

###########################################################################

def truncate_to_columns(text, max_columns):
   """
      use: NeoMatrixDisplay::truncateToColumns
   """
   if (len(text) <= max_columns):
      return(text)
   if (max_columns <= 3):
      return(text[:max_columns])
   return(text[:max_columns - 3] + "...")

###########################################################################

class NeoMatrixDisplay:
   """
      name: NeoMatrixDisplay
      use:  adapters/NeoMatrixDisplay: the firmware's bordered
            three-line card (layout = classic) or the 128x72 wall layout,
            plus loading screen and one-line messages
   """
   def __init__(self, width, height, color, settings):
      self.matrix   = Matrix(width, height)
      self.color    = color
      self.settings = settings
                               # a Sixel logo to draw over the panel:
                               # {"key", "image", "x", "y", "size"}
      self.overlay  = None

   ########################################################################

   def card_lines(self, f):
      """
         post: returns the three lines the firmware draws: airline,
               origin>destination, aircraft
      """
      airline = (f.airline_display_name_full or f.operator_iata or
                 f.operator_icao or f.operator_code or f.ident)
      if (self.settings["route_codes"] == "iata"):
         org = f.origin.code_iata or f.origin.code_icao
         dst = f.destination.code_iata or f.destination.code_icao
      else:
         org = f.origin.code_icao
         dst = f.destination.code_icao
      route    = (org + ">" + dst) if (org or dst) else ""
      aircraft = f.aircraft_display_name_short or f.aircraft_code
      return([airline, route, aircraft])

   ########################################################################

   def readings(self, f):
      """
         post: returns {"alt", "spd", "trk", "vr"} as display strings in
               the configured units; "--" when the feed has no value
      """
      s   = f.state
      st  = self.settings
      out = {}
      if (s.on_ground):
         out["alt"] = "GND"
      elif (math.isnan(s.baro_altitude)):
         out["alt"] = "--"
      elif (st["altitude_unit"] == "m"):
         out["alt"] = f"{s.baro_altitude:,.0f}M"
      else:
                               # ADS-B reports in 25 ft steps; rounding
                               # hides the metres round trip (OpenSky)
         feet       = round(s.baro_altitude / 0.3048 / 25.0) * 25
         out["alt"] = f"{feet:,.0f}FT"
      v    = s.velocity
      unit = st["speed_unit"]
      if (math.isnan(v)):
         out["spd"] = "--"
      elif (unit == "mach"):
                               # sea-level speed of sound; close enough
         out["spd"] = f"M{v / 340.29:.2f}"
      else:
         factor, label = {"kt" : (1.943844, "KT"),
                          "mph": (2.236936, "MPH"),
                          "kmh": (3.6,      "KM/H"),
                          "mps": (1.0,      "M/S")}[unit]
         out["spd"] = f"{v * factor:,.0f}{label}"
      t = s.heading
      if (math.isnan(t)):
         out["trk"] = "--"
      else:
         card = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][
                   int(((t % 360) + 22.5) // 45) % 8]
         out["trk"] = {"deg" : f"{t % 360:03.0f}°",
                       "card": card,
                       "both": f"{t % 360:03.0f}° {card}"}[st["track_unit"]]
      r = s.vertical_rate
      if (s.on_ground):
         out["vr"] = ""
      elif (math.isnan(r)):
         out["vr"] = "--"
      else:
                               # under ~64 ft/min is just noise: level
         arrow = (     "↑" if (r > 0.33)
                  else "↓" if (r < -0.33)
                  else "")
         if (not arrow):
            out["vr"] = "LEVEL"
         elif (st["vertical_rate_unit"] == "mps"):
            out["vr"] = f"{arrow}{abs(r):.1f}M/S"
         else:
            out["vr"] = f"{arrow}{abs(r) * 196.8504:,.0f}FPM"
      return(out)

   ########################################################################

   @staticmethod
   def lr(left, right, width):
      """
         post: left and right ends of one line, padded to width
      """
      left = left[:max(0, width - len(right) - 1)] if (right) else left
      return(left + " " * max(1, width - len(left) - len(right)) + right
             if (right) else left[:width])

   ########################################################################

   def code(self, ap):
      """
         post: an airport code in the configured style (KPIT or PIT)
      """
      if (self.settings["route_codes"] == "iata"):
         return(ap.code_iata or ap.code_icao)
      return(ap.code_icao or ap.code_iata)

   ########################################################################

   def flight_label(self, f):
      """
         post: the flight number (UA1179) if known, else the callsign,
               else the airline
      """
      return(f.ident_iata or f.ident or f.ident_icao or
             f.airline_display_name_full or f.state.registration)

   ########################################################################

   def route_text(self, f):
      org = self.code(f.origin)
      dst = self.code(f.destination)
      return(f"{org}>{dst}" if (org and dst) else "")

   ########################################################################

   @staticmethod
   def clock(epoch):
      """
         post: "18:52"-style local time (24-hour clock), or "" when
               unknown
      """
      if (not epoch):
         return("")
      return(time.strftime("%H:%M", time.localtime(epoch)))

   ########################################################################

   def phase(self, f):
      """
         use:  what the plane is doing, for the bottom line
         post: returns (text, state); state is "origin" (on the ground
               at the origin, not yet departed), "approach", "landing",
               "landed" or "" for anything else
      """
      s   = f.state
      org = f.origin
      dst = f.destination
      vr  = 0.0 if (math.isnan(s.vertical_rate)) else s.vertical_rate
      to_dst = (     None if (math.isnan(dst.lat) or math.isnan(s.lat))
                else haversine_km(s.lat, s.lon, dst.lat, dst.lon))
      to_org = (     None if (math.isnan(org.lat) or math.isnan(s.lat))
                else haversine_km(s.lat, s.lon, org.lat, org.lon))
      if (s.on_ground):
         if ((to_dst is not None) and (to_dst <= 8)):
            return(f"Landed at {self.code(dst)}", "landed")
         if ((to_org is not None) and (to_org <= 8)):
            return(f"At {self.code(org)}", "origin")
         return("On the ground", "")
      if (to_dst is not None):
                               # height above the destination's runways
         agl = (     None if (math.isnan(s.baro_altitude))
                else s.baro_altitude / 0.3048 - dst.elev_ft)
         if ((to_dst <= 15) and (agl is not None) and (agl <= 3000) and
             (vr <= 0.5)):
            return(f"Landing at {self.code(dst)}", "landing")
                               # descending faster than ~200 ft/min
         if ((to_dst <= 60) and (vr < -1.0)):
            return(f"Approaching {self.code(dst)}", "approach")
      if ((to_org is not None) and (to_org <= 40) and (vr > 1.0)):
         return(f"Departing {self.code(org)}", "")
      if (f.where):
         return(f.where, "")
      if (to_dst is not None):
         return(f"En route to {self.code(dst)}", "")
      return("", "")

   ########################################################################

   def pages(self, f):
      """
         post: the pages shown for flight f: "wall" (the 128x72 layout),
               "card" (the firmware's) or "missing"
      """
      if (f.missing):
         return(["missing"])
      return(["card"] if (self.settings["layout"] == "classic")
             else ["wall"])

   ########################################################################

   def text_lines(self, f):
      """
         use:  the flight as plain text, for -o and the text style
         post: the first three lines are the top lines (any may be ""),
               then readings, times and what the plane is doing
      """
      if (f.missing):
         return([f.ident, "not airborne or not found", ""])
      if (self.settings["layout"] == "classic"):
         return(self.card_lines(f))
      r     = self.readings(f)
      pct   = "" if (math.isnan(f.progress)) else f" {f.progress:.0f}%"
      route = self.route_text(f)
      lines = [self.flight_label(f),
               (route + pct) if (route) else "Route unknown",
               self.aircraft_text(f, 30),
               (f"{r['alt']}  {r['vr']}  {r['spd']}  {r['trk']}")
                  .replace("↑", "+").replace("↓", "-")
                  .replace("°", "").strip()]
      off   = self.clock(f.off_time)
      on    = self.clock(f.eta)
      times = (     self.flight_times(f, self.phase(f)[1]) if (route)
               else None)
      if (route and (off or on or times)):
         lines.append(f"OFF {off or '--'}  ON {on or '--'}" +
                      (     f"  FLOWN {times[0][0]}  TO GO {times[1][0]}"
                       if (times)
                       else ""))
      lines.append(self.phase(f)[0])
      return(lines)

   ########################################################################

   def show_flight(self, f, page = "wall"):
      self.overlay = None
      m = self.matrix
      w = m.width
      h = m.height
      m.fill_screen()
      m.draw_rect(0, 0, w, h, self.color)
      if (page == "wall"):
         self.show_wall(f)
         return
      padding  = 2
      inner_w  = w - 2 - 2 * padding
      inner_h  = h - 2 - 2 * padding
      max_cols = inner_w // 6
      total    = 3 * 8 + 2 * 1
      y        = 1 + padding + (inner_h - total) // 2
      lines    = (     [f.ident, "NOT FOUND", "OR NOT AIRBORNE"]
                  if (page == "missing")
                  else self.card_lines(f))
      for line in lines:
         m.draw_text(1 + padding, y, truncate_to_columns(line, max_cols),
                     self.color)
         y += 8 + 1

   ########################################################################

   def aircraft_text(self, f, cols):
      """
         post: the fullest aircraft name that fits in cols characters
      """
      for name in (f.aircraft_display_name_full,
                   f.aircraft_display_name_short, f.aircraft_code):
         if (name and (len(name) <= cols)):
            return(name)
      return(truncate_to_columns(f.aircraft_display_name_short or
                                 f.aircraft_code, cols))

   ########################################################################

   def pair(self, choices, cols):
      """
         use:  first (left, right) pair that fits on one line, from
               the most to the least descriptive
      """
                               # two spaces at least between the halves
      for left, right in choices:
         if (len(left) + 2 + len(right) <= cols):
            return(self.lr(left, right, cols))
      return(self.lr(*choices[-1], cols))

   ########################################################################

   def show_wall(self, f):
      """
         use:  the wall layout on a 128x72 panel, 5x7 font:
                  logo 26x26 | flight number (light blue) / route  % /
                               aircraft
                  altitude                          speed
                  climb/descent                    track
                  what the plane is doing (blue at the gate,
                     green in the air, red when arriving)
                  takeoff time ---- green progress bar ---- landing time
                                time flown | time to go (under the marker)
      """
      m = self.matrix
      w = m.width
      x = 3
                               # the logo's space is kept even when there is
                               # nothing to show in it, so the text never
                               # moves
      if (self.settings["show_logo"]):
         x = 3 + LOGO_SIZE + 3
      if (self.settings["show_logo"] and f.logo):
         if (self.settings.get("sixel") and f.logo_image):
                               # left dark: the renderer paints the logo
                               # there as a picture
            self.overlay = {"key"  : f.logo_key,
                            "image": f.logo_image,
                            "x"    : 3,
                            "y"    : 3,
                            "size" : LOGO_SIZE}
         else:
            m.draw_image(3, 3, f.logo)
      cols  = (w - 3 - x) // 6
      route = self.route_text(f)
      pct   = "" if (math.isnan(f.progress)) else f"{f.progress:.0f}%"
      lines = [self.flight_label(f),
               self.lr(route, pct, cols) if (route) else "Route unknown",
               self.aircraft_text(f, cols)]
      for i, line in enumerate(lines):
                               # the flight number is light blue
         m.draw_text(x, 3 + 9 * i, truncate_to_columns(line, cols),
                     LT_BLUE if (i == 0) else self.color)
      if (route):
         self.draw_bar(60, f, self.phase(f)[1])
         self.draw_flight_times(64, f, self.phase(f)[1])
      full = (w - 6) // 6
      r    = self.readings(f)
                               # no ALT/SPD/TRK/VR labels: they only fit
                               # some of the time on a 20-character line;
                               # the climb rate's unit goes if it must
      vr_short = re.sub(r"(FPM|M/S)$", "", r["vr"])
      text, state = self.phase(f)
                               # altitude before speed, as in an ATC
                               # data block
      m.draw_text(3, 30, self.pair([(r["alt"], r["spd"])], full),
                  self.color)
                               # vertical on the left (altitude, then
                               # climb), horizontal on the right (speed,
                               # then track), as is usual
      m.draw_text(3, 39, self.pair([(r["vr"], r["trk"]),
                                    (vr_short, r["trk"])], full),
                  self.color)
      m.draw_text(3, 48, truncate_to_columns(text, full),
                               # light blue (as the flight number) while
                               # it waits at the origin, green in the
                               # air, red as the flight ends; white for a
                               # plane on the ground anywhere else
                  (     RED     if (state in ("approach", "landing",
                                                "landed"))
                   else LT_BLUE if (state == "origin")
                   else GREEN   if (not f.state.on_ground)
                   else self.color))

   ########################################################################

   def bar_span(self):
      """
         post: (x0, x1), the first and last columns of the progress bar;
               room is kept at each end for the takeoff/landing times
               ("18:52" or "--:--"), with the same gap on both sides
      """
      m    = self.matrix
      slot = m.tiny_width("00:00")
      gap  = 3
                               # the left time starts at column 3, the
                               # right one ends at width - 5
      return(3 + slot + gap, m.width - 5 - slot - gap)

   ########################################################################

   def marker_x(self, f):
      """
         post: the column at the centre of the bar's 3x3 marker, or None
               when the progress isn't known
      """
      if (math.isnan(f.progress)):
         return(None)
      x0, x1 = self.bar_span()
      fill   = int((x1 - x0 - 2) * max(0.0, min(100.0, f.progress)) / 100.0)
      return(x0 + fill + 1)

   ########################################################################

   @staticmethod
   def duration(seconds):
      """
         post: "1:42" (hours:minutes) for seconds, or "-:--" for None
      """
      if (seconds is None):
         return("-:--")
      minutes = max(0, int(round(seconds / 60.0)))
      return(f"{minutes // 60}:{minutes % 60:02d}")

   ########################################################################

   def flight_times(self, f, state):
      """
         post: ((time flown, colour), (time to go, colour)) as text
         imp:  before takeoff both are white (the text colour) and the
               time flown is 0:00; once airborne the time flown turns
               green; once landed both turn red: the time flown is the
               whole flight's time and the time to go is 0:00
      """
      now = time.time()
      if (state == "origin"):
         return((self.duration(0), self.color),
                (self.duration(f.eta - now if (f.eta) else None),
                 self.color))
      if (state == "landed"):
         total = (     f.eta - f.off_time if (f.eta and f.off_time)
                  else None)
         return((self.duration(total), RED), (self.duration(0), RED))
      return((self.duration(now - f.off_time if (f.off_time) else None),
              GREEN),
             (self.duration(f.eta - now if (f.eta) else None),
              self.color))

   ########################################################################

   def draw_flight_times(self, y, f, state):
      """
         use:  time flown and time to go in the 3x5 font, either side of
               the bar's marker; slid inward when the marker is near
               either end of the bar
      """
      mx = self.marker_x(f)
      if (mx is None):
         return
      m                      = self.matrix
      (flown, fc), (rem, rc) = self.flight_times(f, state)
      lw                     = m.tiny_width(flown)
      rw                     = m.tiny_width(rem)
                                 # flown ends 2 px left of the marker,
                                 # to go starts 1 px right of it; the
                                 # extra pixel evens out the look since
                                 # digits are drawn left-aligned in
                                 # their cells
      left                   = max(3, min(mx - 3 - lw,
                                          m.width - 4 - (lw + 6 + rw)))
      m.draw_tiny(left, y, flown, fc)
      m.draw_tiny(left + lw + 6, y, rem, rc)

   ########################################################################

   def draw_bar(self, y, f, state = ""):
      """
         use:  3 px progress bar: dim track, flown part, a 3x3 marker
               for the plane; small takeoff and landing times at the
               ends, "--:--" when not known, so the bar is the same
               length on every flight
         usage: state from phase(): the bar turns red once the plane has
               landed, green until then
      """
      lit, dim = (     (RED, DIM_RED) if (state == "landed")
                  else (GREEN, DIM_GREEN))
      m   = self.matrix
      off = self.clock(f.off_time) or "--:--"
      on  = self.clock(f.eta) or "--:--"
      x0, x1 = self.bar_span()
      m.draw_tiny(3, y - 2, off, self.color)
      m.draw_tiny(m.width - 4 - m.tiny_width(on), y - 2, on, self.color)
      for i in range(x0, x1 + 1):
         m.pixel(i, y, dim)
      if (math.isnan(f.progress)):
         return
      fill = int((x1 - x0 - 2) * max(0.0, min(100.0, f.progress)) / 100.0)
      for i in range(x0, x0 + fill):
         m.pixel(i, y, lit)
      for j in range(y - 1, y + 2):
         for i in range(x0 + fill, x0 + fill + 3):
            m.pixel(i, j, lit)

   ########################################################################

   def show_loading(self):
      self.overlay = None
      m = self.matrix
      m.fill_screen()
      m.draw_rect(0, 0, m.width, m.height, (255, 255, 255))
      m.draw_text((m.width - 3 * 6) // 2, (m.height - 8) // 2 - 2, "...",
                  self.color)

   ########################################################################

   def show_message(self, message):
      self.overlay = None
      m = self.matrix
      m.fill_screen()
      m.draw_text(0, (m.height - 6) // 2,
                  truncate_to_columns(message, m.width // 6), self.color)

###########################################################################
###
### a p p l i c a t i o n
###
###########################################################################

def signal_ready():
   """
      use:  tells the console that started this process in the
            background (FlightApp.detach) that its window is showing;
            does nothing after the first call or when not started so
   """
   path = os.environ.pop(READY_ENV, "")
   if (path):
      try:
         with open(path, "w", encoding = "utf-8") as handle:
            handle.write(str(os.getpid()))
      except OSError:
         pass

###########################################################################

class FlightApp:
   """
      name: FlightApp
      use:  what flightwall's and flightmap's MAIN share: settings, the
            fetcher chain, place lookup and starting in the background
   """
   def __init__(self, exec_name):
      self.self_name = os.path.basename(exec_name)

   ########################################################################

   def load_settings(self, path):
      """
         post: returns a flat dict of settings; writes the default file
               first when it does not exist
      """
      if (not os.path.isfile(path)):
         try:
            with open(path, "w", encoding = "utf-8") as handle:
               handle.write(DEFAULT_INI)
            print(f"{self.self_name}: wrote default settings to {path}",
                  file = sys.stderr)
         except OSError as error:
            print(f"{self.self_name}: cannot write {path}: {error}",
                  file = sys.stderr)
      ini = configparser.ConfigParser()
      ini.read_string(DEFAULT_INI)
      try:
         ini.read(path, encoding = "utf-8")
         loc  = ini["location"]
         api  = ini["api"]
         tim  = ini["timing"]
         dsp  = ini["display"]
         hw   = ini["hardware"]
         mp   = ini["map"]
         return({
            "lat"              : loc.getfloat("center_lat"),
            "lon"              : loc.getfloat("center_lon"),
            "radius_km"        : loc.getfloat("radius_km"),
            "track"            : [t for t in re.split(
                                     r"[,\s]+",
                                     ini["tracking"].get("flights").upper())
                                  if (t)],
            "opensky_id"       : api.get("opensky_client_id").strip(),
            "opensky_secret"   : api.get("opensky_client_secret").strip(),
            "aeroapi_key"      : api.get("aeroapi_key").strip(),
            "state_source"     : api.get("state_source").strip().lower(),
            "flight_source"    : api.get("flight_source").strip().lower(),
            "aeroapi_dollars"  : self._aeroapi_dollars(path, api),
            "use_cdn"          : api.getboolean("use_flightwall_cdn"),
            "fetch_interval"   : max(5, tim.getint(
                                           "fetch_interval_seconds")),
            "cycle_seconds"    : max(1, tim.getint(
                                           "display_cycle_seconds")),
            "brightness"       : dsp.getint("brightness"),
            "text_color"       : dsp.get("text_color").strip().lstrip("#"),
            "route_codes"      : dsp.get("route_codes").strip().lower(),
            "show_unidentified": dsp.getboolean("show_unidentified"),
            "style"            : self.choice(dsp, "style",
                                             ("half", "gui", "text")),
                               # "full" was the 1.1 name of the new layout
            "layout"           : self.choice(dsp, "layout",
                                             ("wall", "classic", "full")
                                             ).replace("full", "wall"),
            "show_logo"        : dsp.getboolean("show_logo"),
            "logo_url"         : dsp.get("logo_url").strip(),
            "logo_graphics"    : self.choice(dsp, "logo_graphics",
                                             ("auto", "sixel", "leds")),
            "speed_unit"       : self.choice(dsp, "speed_unit",
                                             ("kt", "mph", "kmh", "mps",
                                              "mach")),
            "altitude_unit"    : self.choice(dsp, "altitude_unit",
                                             ("ft", "m")),
            "vertical_rate_unit": self.choice(dsp, "vertical_rate_unit",
                                              ("fpm", "mps")),
            "track_unit"       : self.choice(dsp, "track_unit",
                                             ("deg", "card", "both")),
            "map_radius_km"    : mp.getfloat("radius_km"),
            "width"            : (hw.getint("tile_pixel_w") *
                                  hw.getint("tiles_x")),
            "height"           : (hw.getint("tile_pixel_h") *
                                  hw.getint("tiles_y"))})
      except (configparser.Error, ValueError, KeyError) as error:
         raise(ExceptionClass(f"bad settings in {path}: {error}",
                              self.self_name))

   ########################################################################

   @staticmethod
   def _aeroapi_dollars(path, api):
      """
         post: returns the AeroAPI spending limit in US dollars
         imp:  a settings file from before has aeroapi_monthly_limit, a
               count of $0.005 lookups, and no aeroapi_monthly_dollars;
               the count is turned into dollars
      """
      own = configparser.ConfigParser()
      try:
         own.read(path, encoding = "utf-8")
      except configparser.Error:
         pass
      if ((not own.has_option("api", "aeroapi_monthly_dollars")) and
          own.has_option("api", "aeroapi_monthly_limit")):
         return(max(0, own.getint("api", "aeroapi_monthly_limit")) *
                AEROAPI_COST_FLIGHT)
      return(max(0.0, api.getfloat("aeroapi_monthly_dollars")))

   ########################################################################

   @staticmethod
   def size(text):
      """
         post: returns (width, height) from "160x48"; raises ValueError
      """
      w, h = [int(v) for v in text.strip().lower().split("x")]
      if (not ((24 <= w <= 1000) and (8 <= h <= 200))):
         raise(ValueError(f"panel size {text} out of range"))
      return(w, h)

   ########################################################################

   @staticmethod
   def choice(section, key, allowed):
      """
         post: returns the lower-cased value; raises ValueError naming
               the allowed values when it is not one of them
      """
      value = section.get(key).strip().lower()
      if (value not in allowed):
         raise(ValueError(f"{key} = {value}; use one of "
                          f"{', '.join(allowed)}"))
      return(value)

   ########################################################################

   def build_fetcher(self, st, demo):
      wall = (st["layout"] == "wall")
      if (demo):
         fake = DemoFetcher()
         return(FlightDataFetcher(fake, fake, None, st, None, fake,
                                  DemoPlaces if (wall) else None),
                "demo")
      want = st["state_source"]
      if ((want == "opensky") or
          ((want == "auto") and st["opensky_id"] and st["opensky_secret"])):
         if (not (st["opensky_id"] and st["opensky_secret"])):
            raise(ExceptionClass("state_source = opensky needs "
                                 "opensky_client_id and "
                                 "opensky_client_secret", self.self_name))
         states = OpenSkyFetcher(st["opensky_id"], st["opensky_secret"])
         names  = ["opensky"]
      else:
         states = AdsbFetcher()
         names  = ["airplanes.live"]
      want   = st["flight_source"]
      backup = None
      if ((want == "aeroapi") and (not st["aeroapi_key"])):
         raise(ExceptionClass("flight_source = aeroapi needs "
                              "aeroapi_key", self.self_name))
      if (st["aeroapi_key"] and (want in ("aeroapi", "auto"))):
                               # tracked arrival times go stale; refresh
                               # every 10 minutes (each refresh is billed)
         aero = AeroAPIFetcher(st["aeroapi_key"], 1800,
                               AeroBudget(st["aeroapi_dollars"]))
      if (want == "aeroapi"):
         flights = aero
         names.append("aeroapi")
      else:
         flights = AdsbdbFetcher()
         names.append("adsbdb")
         if ((want == "auto") and st["aeroapi_key"]):
            backup = aero
            names.append("aeroapi")
      cdn   = FlightWallFetcher() if (st["use_cdn"]) else None
      logos = None
      if (st["show_logo"] and wall):
         logos = LogoFetcher(st["logo_url"],
                             os.path.join(os.path.dirname(
                                os.path.abspath(__file__)), "logos"))
                               # town names and airport positions for the
                               # bottom line (wall layout only)
      return(FlightDataFetcher(states, flights, cdn, st, logos,
                               AdsbdbFetcher(),
                               PlaceIndex if (wall) else None,
                               AirportDB  if (wall) else None,
                               backup,
                               # followed flights are found in the ADS-B
                               # feed (OpenSky can only find a callsign
                               # by downloading the whole world, 4
                               # credits a time)
                               (     states if (isinstance(states,
                                                           AdsbFetcher))
                                else AdsbFetcher())),
             "+".join(names))

   ########################################################################

   def split_args(self, rest):
      """
         use:  sorts the command line's arguments: three or four letters
               are an airport code (IATA PIT, ICAO KPIT); a letter
               followed by letters and at least one digit is a flight to
               follow (UA1179, UAL1179, N512GA); anything else is part
               of a place name ("brighton heights, pa")
         usage: flights may also be given comma-separated (UA1179,DL402)
         post: returns (place, flights): place is "" or one airport code
               or place name; flights upper-cased, in order, once each
      """
      codes   = []
      words   = []
      flights = []
      for arg in rest:
                               # a quoted place name keeps its spaces and
                               # commas
         parts = [arg] if (re.search(r"\s", arg)) else arg.split(",")
         for part in parts:
            part = part.strip()
            if (not part):
               continue
            if (re.fullmatch(r"[A-Za-z]{3,4}", part)):
               codes.append(part.upper())
            elif (re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", part) and
                  re.search(r"[0-9]", part)):
               if (part.upper() not in flights):
                  flights.append(part.upper())
            else:
               words.append(part)
      if ((len(codes) > 1) or (codes and words)):
         self.usage()
         raise(ExceptionClass("give one airport code or one place name "
                              "(a place name of three or four letters, "
                              "or one with such a word in it, goes in "
                              "quotes with a comma: \"erie, pa\")",
                              self.self_name, E_USAGE))
      if (len(flights) > MAX_FOLLOW):
         raise(ExceptionClass(f"follow at most {MAX_FOLLOW} flights",
                              self.self_name, E_USAGE))
      return((codes[0] if (codes) else " ".join(words)), flights)

   ########################################################################

   def locate(self, place):
      """
         use:  the place argument -> where to centre the area
         post: returns (lat, lon, label); three letters are looked up as
               an IATA code (PIT), four as an ICAO code (KPIT), and
               anything else, or a code no airport has, as a place name
      """
      if (re.fullmatch(r"[A-Za-z]{3,4}", place)):
         if (not os.path.isfile(data_path("airports.csv"))):
            print(f"{self.self_name}: downloading the airport list "
                  "(once, about 12 MB)", file = sys.stderr)
         found = (     AirportDB.iata(place) if (len(place) == 3)
                  else AirportDB.icao(place))
         if (found):
            return(found["lat"], found["lon"],
                   f"{found['name']} ({place.upper()})")
         print(f"{self.self_name}: no airport has the code "
               f"{place.upper()}; looking it up as a place name",
               file = sys.stderr)
      try:
         hit = geocode(place)
      except FetchError as error:
         raise(ExceptionClass(f"cannot look up {place}: {error}",
                              self.self_name))
      if (hit is None):
         raise(ExceptionClass(f"cannot find a place called {place}",
                              self.self_name, E_USAGE))
      return(hit)

   ########################################################################

   def detach(self, args, script = None, wait = True):
      """
         use:  starts a script (by default the one running) again as a
               separate process with the given arguments and waits until
               its window is showing, so the command prompt comes back
               only then (the Windows equivalent of running it in the
               background with &); flightwall -dgui, flightmap, and
               flightwall's Map button
         usage: wait = False returns at once with the new process's id
               (for a window starting another window)
         post: returns E_SUCCESS once the window is up, E_FAIL when the
               new process ended first, the process id when not waiting,
               or None when there is no tkinter (flightwall then draws
               the panel in this console instead)
         imp:  Windows: pythonw.exe when it is beside python.exe, and
               CREATE_NO_WINDOW with a hidden window, so no console
               window flashes up; Linux: a new session. The new process
               writes the file named in FLIGHTWALL_READY after its first
               frame; its errors go to <script>_gui.log beside the
               script, since it has no console to show them in
      """
      try:
         import tkinter
      except ImportError:
         return(None)
      script  = os.path.abspath(script or sys.argv[0])
      name    = os.path.splitext(os.path.basename(script))[0]
      python  = sys.executable
      flags   = 0
      startup = None
      if (os.name == "nt"):
         windowed = os.path.join(os.path.dirname(python), "pythonw.exe")
         if (os.path.isfile(windowed)):
            python = windowed
                               # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP;
                               # no console of its own, none borrowed
         flags   = 0x08000000 | 0x00000200
         startup = subprocess.STARTUPINFO()
         startup.dwFlags     |= subprocess.STARTF_USESHOWWINDOW
         startup.wShowWindow  = 0
      ready = os.path.join(tempfile.gettempdir(),
                           f"{name}_ready_{os.getpid()}.txt")
      try:
         os.remove(ready)
      except OSError:
         pass
      env               = dict(os.environ)
      env[DETACHED_ENV] = "1"
      env[READY_ENV]    = ready
      log_path          = data_path(f"{name}_gui.log")
      log_start         = (     os.path.getsize(log_path)
                           if (os.path.isfile(log_path))
                           else 0)
      log = open(log_path, "a", encoding = "utf-8")
      try:
         child = subprocess.Popen(
                    [python, script] + list(args),
                    stdin             = subprocess.DEVNULL,
                    stdout            = log,
                    stderr            = log,
                    env               = env,
                    close_fds         = True,
                    creationflags     = flags,
                    startupinfo       = startup,
                    start_new_session = (os.name != "nt"))
      finally:
         log.close()
      if (not wait):
         return(child.pid)
      print(f"{self.self_name}: starting the window...", end = "",
            file = sys.stderr, flush = True)
                               # first-run downloads (town and airport
                               # lists) can take a while; keep waiting as
                               # long as the process is alive
      shown = False
      while (child.poll() is None):
         if (os.path.isfile(ready)):
            shown = True
            break
         time.sleep(0.1)
      try:
         os.remove(ready)
      except OSError:
         pass
      if (shown):
         print(f" running (process {child.pid})", file = sys.stderr)
         return(E_SUCCESS)
      print(" failed", file = sys.stderr)
      try:
         with open(log_path, "r", encoding = "utf-8",
                   errors = "replace") as handle:
            handle.seek(log_start)
            text = handle.read().strip()
      except OSError:
         text = ""
      if (text):
         print(text, file = sys.stderr)
      else:
         print(f"{self.self_name}: the window's process ended (exit "
               f"code {child.returncode}); see {log_path}",
               file = sys.stderr)
      return(E_FAIL)

###########################################################################
###
### f l i g h t w a l l   t o   f l i g h t m a p
###
###########################################################################

def follow_list(text):
   """
      use:  the Flight(s) box's text -> the flights to follow
      post: returns idents upper-cased, in order, once each; commas and
            spaces both separate them, other punctuation (N-512GA) is
            dropped
   """
   out = []
   for word in re.split(r"[,\s]+", text.upper()):
      word = re.sub(r"[^A-Z0-9]", "", word)
      if (word and (word not in out)):
         out.append(word)
   return(out)

###########################################################################

def flight_to_dict(f):
   """
      post: a flight as plain data for sending to flightmap (no logo)
   """
   d = dataclasses.asdict(f)
   for k in ("logo", "logo_image", "logo_key"):
      d.pop(k, None)
   return(d)

###########################################################################

###########################################################################

class MapLink:
   """
      name: MapLink
      use:  flightwall's end: finds a running flightmap (or starts one)
            and sends it each fetch's flights; hears back when the
            flights to follow are changed in the map's Flight(s) box
      usage: open(app, args) when the Map button is pressed; send(...)
            after every fetch; on_follow(idents) is called (from another
            thread) with the map's new list
   """
   def __init__(self, on_follow = None):
      self.sock      = None
      self.lock      = threading.Lock()
      self.last      = None
      self.active    = False
      self.on_follow = on_follow

   ########################################################################

   def _connect(self):
      try:
         with open(data_path(PORT_FILE), "r", encoding = "utf-8") as h:
            port = int(json.load(h)["port"])
         sock = socket.create_connection(("127.0.0.1", port), timeout = 2)
      except (OSError, ValueError, KeyError, TypeError):
         return(None)
                               # no time limit once connected: the reader
                               # waits for as long as the map is open
      sock.settimeout(None)
      threading.Thread(target = self._read, args = (sock,),
                       daemon = True).start()
      return(sock)

   ########################################################################

   def _read(self, sock):
      """
         use:  messages from flightmap, one JSON object a line:
               {"cmd": "follow", "flights": [...]}
      """
      buf = b""
      while (True):
         try:
            chunk = sock.recv(65536)
         except OSError:
            return
         if (not chunk):
            return
         buf += chunk
         while (b"\n" in buf):
            line, buf = buf.split(b"\n", 1)
            try:
               message = json.loads(line.decode("utf-8"))
            except ValueError:
               continue
            if ((message.get("cmd") == "follow") and self.on_follow):
               self.on_follow(follow_list(" ".join(
                                 message.get("flights") or [])))

   ########################################################################

   def _send(self, message):
      data = (json.dumps(message, separators = (",", ":")) + "\n").encode(
                                                                  "utf-8")
      with self.lock:
         if (self.sock is None):
            self.sock = self._connect()
         if (self.sock is None):
            return(False)
         try:
            self.sock.sendall(data)
            return(True)
         except OSError:
            try:
               self.sock.close()
            except OSError:
               pass
            self.sock = None
            return(False)

   ########################################################################

   def open(self, app, args):
      """
         use:  the Map button: brings a running flightmap to the front,
               or starts one fed by this flightwall
      """
      self.active = True
      if (self._send({"cmd": "raise"})):
         if (self.last):
            self._send(self.last)
         return
      app.detach(["-F"] + list(args), script = data_path("flightmap.py"),
                 wait = False)
      def wait_and_send():
                               # it takes a moment to open its window and
                               # start listening
         for i in range(100):
            time.sleep(0.2)
            if (self._send({"cmd": "hello"})):
               if (self.last):
                  self._send(self.last)
               return
      threading.Thread(target = wait_and_send, daemon = True).start()

   ########################################################################

   def send(self, flights, status, follow = (), lock = ()):
      """
         usage: follow: the idents being followed (for the map's
               Flight(s) box); lock: those given on the command line,
               whose tags and routes the map keeps shown
      """
      message   = {"cmd": "flights", "status": status,
                   "flights": [flight_to_dict(f) for f in flights],
                   "follow": list(follow), "lock": list(lock)}
      self.last = message
      if (self.active):
         self._send(message)
