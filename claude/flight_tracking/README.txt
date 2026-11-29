flightwall - TheFlightWall_OSS in a terminal
============================================

A Python port of the TheFlightWall_OSS firmware
(github.com/AxisNimble/TheFlightWall_OSS). Instead of driving an LED
wall from an ESP32, it draws the LED panel in a terminal window. No
browser and no extra packages: just Python 3.8 or later.

Three files, kept together in one folder:
- flightwall.py: the LED panel (this README)
- flightmap.py:  the flights on a map, in a window (see "flightmap")
- flightdata.py: code the two share; not run on its own

Run
---
   python flightwall.py PIT                    around an airport
   python flightwall.py KPIT                   (ICAO code also works)
   python flightwall.py "brighton heights, pa"    around a place
   python flightwall.py -x40.484,-80.037 -r8    around a position
   python flightwall.py UA1179 N512GA          follow flights
   python flightwall.py PIT UA1179             both
   python flightwall.py                         use the .ini
   python flightwall.py -D                      demo, no network
   python flightwall.py -dgui PIT               in a window
   python flightwall.py -o PIT                  print once, exit
   python flightwall.py -h                      all options

Ctrl+C stops it. With -dgui the window runs as a separate process
(like & on Linux): the command prompt comes back as soon as the window
is showing, or with the error if it could not start. Close the window
to stop it.

Options
-------
   -xLAT,LON    centre of the area
   -rKM         radius in km
   -cFILE       settings file (default flightwall.ini)
   -dDISPLAY    half (LED panel in the terminal, default), gui (a
                window drawn as an LED board) or text (plain lines)
   -gWxH        panel size for layout = classic (the wall layout is
                always 128x72)
   -lFILE       write the log to FILE
   -o           fetch once, print the flights as text and exit
   -D           demo data, no network needed
   -v           more detail in the log (-vv for more)
   -h           help

Values attach directly to the letter: -r15, not -r 15.

The other arguments are sorted by their shape:
- three or four letters: an airport code to centre on, IATA (PIT) or
  ICAO (KPIT). A code no airport has is looked up as a place name.
- a letter, then letters and at least one digit: a flight to follow,
  anywhere: a flight number (UA1179), callsign (UAL1179) or tail
  number (N512GA). Up to 5; commas also separate them (UA1179,DL402).
- anything else: a place name, in quotes if it has spaces or a word of
  three or four letters: "brighton heights, pa", "erie, pa".
-x and a place can't be used together.

Following flights
-----------------
While flights are followed, the panel shows only them (NOT FOUND OR
NOT AIRBORNE for one not sending ADS-B right now, e.g. still at the
gate); with none followed it shows the planes nearby as before. The
[tracking] flights setting gives a list to follow when the command
line gives none.

With -dgui the Flight(s) box at the top of the window changes the
list, as stock_tracker's Ticker(s) box does: type flights separated by
spaces or commas and press Enter (or click away from the box); a
flight deleted from the box is dropped once you pause typing; Escape
puts the box back. The list is not kept between runs.

The Map button's map shows the followed flights and the planes nearby
too. Its own Flight(s) box and flightwall's are the same list: change
either and the other follows. The tags and routes of flights given on
the command line are kept shown on the map from the start (a click
or double-click hides them as usual).

A flight number must start with a letter, so one whose airline code
starts with a digit (Endeavor Air's 9E) is given by its callsign
instead: EDV and the number.

The display (layout = wall)
---------------------------
A 128 x 72 LED panel with the firmware's 5x7 font. At full size it
needs a terminal of 128 columns by 37 rows.

   [logo]  flight number (UA1179), else callsign or airline
           route and % flown (KEWR>KDEN  48%)
           aircraft (Boeing 737-900 when it fits)
   altitude                          speed
   climb/descent rate      track (heading)
   what the plane is doing
   takeoff time ---green progress bar--- landing time
                   time flown | time to go

The line above the bar says At KPIT (on the ground, not yet departed),
Departing KPIT, Over <town>, Near <town>, Approaching KBOS, Landing at
KBOS or Landed at KBOS. "At" is light blue (like the flight number);
once the plane is in the air the line is green; Approaching, Landing
at and Landed at are red. The flight number is light blue; the climb
arrow is light green and the descent arrow light red. The progress
bar is green, and turns red once the plane has landed. The climb
rate's unit is dropped when the line would be too long.
Takeoff and landing times sit at the ends of the bar, "--:--" when
not known. Below the bar's marker are the time flown so far and the
time to go (hours:minutes, "-:--" when not known). Both start white;
at takeoff the time flown turns green; once landed both turn red: the
time flown shows the whole flight's time and the time to go is 0:00. With
AeroAPI the times are FlightAware's. With the free route data the
landing time is estimated in the air, and flightwall notes
the time it sees a plane take off (last seen on the ground, now in
the air) and land (last seen in the air, now on the ground at its
destination), to within one fetch interval. Private
planes without a route show "Route unknown" and no bar.

Window size: the panel is always drawn pixel for pixel, never
scaled, because a bitmap font can't be resized and stay crisp. In a
smaller window you see its top left part, with the right and/or
bottom edge cut off; in a larger one it is centred at full size.

In a window (-dgui, or style = gui in the .ini) the panel is drawn as
an LED board: square LEDs in a tight grid with thin dark gaps, unlit
LEDs dimly visible, with the status line below. Resize the window
freely: the LEDs grow or shrink with it and stay square and sharp.
The logo is drawn in LEDs there. The window uses tkinter, which comes
with Python on Windows; on Linux it may need the python3-tk package
(without it flightwall falls back to the terminal). Errors from the
window's process, which has no console, go to flightwall_gui.log
beside the script. The Map button under the panel opens flightmap,
showing the same flights.

layout = classic in the .ini gives the original firmware's three-line
card on the [hardware] panel (160 x 32) instead.

Settings
--------
On first run the script writes flightwall.ini next to itself:
location and radius, flights to follow, API keys and data sources,
timing, brightness, text colour, units and logos.
Command-line options override it for that run.

Data sources
------------
Live positions: airplanes.live (free), or OpenSky with an account.
Routes: adsbdb.com (free), with FlightAware AeroAPI (paid per lookup)
as a backup when you set aeroapi_key. Airline logos: images.kiwi.com
(the 128-pixel logo, else the 64-pixel one). To use your own, put
<ICAO>.png or <IATA>.png (e.g. UAL.png) in a "logos" folder beside
the script; any size works.

A flight with no logo (private planes, or an airline without one)
shows a grey outline of the kind of craft instead: airliner, business
jet, turboprop, light aircraft, helicopter, glider, balloon or drone.
The kind comes from the aircraft's type code (B738, C172, EC35...) or,
failing that, the ADS-B category the free feed reports (OpenSky gives
none). When neither tells, the space is left dark; the flight number,
route and aircraft lines never move.

The logo is drawn as a real picture in terminals that can show Sixel
images (Windows Terminal 1.22 or later, and many Linux terminals):
the script asks the terminal at startup. Elsewhere, e.g. an old
cmd.exe console window, it is drawn in LEDs (26 x 26). Set
logo_graphics = leds or sixel in the .ini to choose yourself.

Checking routes
---------------
adsbdb.com looks a route up by callsign alone, and keeps old routes
for flight numbers that have since been re-used (cargo flights
especially: ATN3310 was listed ILN>SFO while flying ABE>AFW). So each
route is checked against where the plane is. A route is rejected when
the plane is well off the line between the two airports, behind its
origin, past its destination, heading away from the destination, or
on the ground at neither airport. A rejected route is replaced with
AeroAPI's when a key is set; otherwise the flight shows "Route
unknown" rather than a wrong route. Each one is noted in the log
when you give -lFILE.

With flight_source = auto (the default) and a key, AeroAPI is asked
only for those rejected routes and for airline callsigns adsbdb
doesn't know, about one lookup per flight per 30 minutes. With
flight_source = aeroapi every flight is looked up there.

AeroAPI's Personal tier gives $5 of lookups free a month ($10 if you
feed FlightAware ADS-B data); a flight lookup costs $0.005, so 1,000
lookups. Beyond that your card is billed. aeroapi_monthly_dollars
(default 4.50) stops AeroAPI calls for the rest of the month once
that much has been spent; the sum is kept in flightwall_aeroapi.json.
Set it to 0 for no limit, or 9.50 if you are a feeder. The sum is an
estimate from list prices ($0.005 a lookup, about $0.012 a flightmap
track); FlightAware's usage page has the real bill. A settings file
that still has the old aeroapi_monthly_limit (a count of lookups) and
no aeroapi_monthly_dollars is read as that many $0.005 lookups.

Files downloaded once and kept beside the script:
- airports.csv: airport codes and positions from OurAirports (public
  domain), about 12 MB, refreshed every 90 days. Downloaded the first
  time you give a three-letter code, or when AeroAPI is used.
- cities1000.zip: towns of 1,000+ people from GeoNames
  (geonames.org, CC BY 4.0), about 10 MB, refreshed every 180 days.
  "Over <town>" is looked up in it on your computer; no online
  service is asked about aircraft positions.
- flightwall_places.json: place names you have looked up, so each
  name is only ever looked up once.

Place names are looked up with OpenStreetMap's Nominatim service.
Data (c) OpenStreetMap contributors, ODbL. Its usage policy is at
https://operations.osmfoundation.org/policies/nominatim/ - in short:
at most one request a second, an identifying User-Agent (the script
sends one), results cached (they are), and no bulk, automatic or
repeated lookups. The script only asks when you type a new place name.

flightmap
---------
The flights on a map, in a window of its own:

   python flightmap.py                      around your .ini location
   python flightmap.py PIT                  around a place (as above)
   python flightmap.py UA1179 DL402         follow flights, with the
                                            planes nearby as well
   python flightmap.py -D                   demo flights
   python flightmap.py -h                   all options

Run on its own it fetches the flights itself, [map] radius_km (50)
around the location. Started from flightwall's Map button (-dgui) it
shows flightwall's flights instead, sent over a connection on this
computer only (127.0.0.1); the port is noted in flightmap.port. Like
-dgui, the command prompt comes back once the window is showing.

The strip at the top has the Flight(s) box (as in flightwall, above)
and a Hide others button: while flights are followed it leaves only
them on the map (Show others brings the rest back). Flights given on
the command line start with their tags and routes kept shown.

Mouse and keys:
- pan: drag, two-finger swipe on a touchpad, or the arrow keys
- zoom: mouse wheel, pinch on a touchpad, or + and -; Home goes back
- point at a plane: its tag (flight number, with the aircraft type
  such as B738 in the top right corner; flight level and speed;
  origin>destination such as LAX>OAK, as far as known) and its
  route: a thick line
  where it has flown, a thin one where it is going
- point at an airport's red target: its IATA code and full name
  (the map, tags and card name airports by IATA code, PIT,
  whatever route_codes says for flightwall)
- click a plane: keep its tag shown (click again to hide)
- double-click a plane: keep its route shown (again to hide)
- right-click a plane: its flight card, in the corner; each plane
  right-clicked gets its own, a little up and across from the last
  (right-clicking a plane whose card is open brings it to the front);
  drag a card anywhere in the window (new cards then open there),
  close it with its x
On Windows a touchpad swipe and a mouse wheel arrive as the same kind
of event; flightmap tells them apart by size (a wheel moves in whole
notches), which works with most precision touchpads.

Planes are drawn turned to their heading: green at the gate, amber in
the air, red arriving or landed. Each plane's flight number is written
behind it, off to its right side, clear of the dots trailing it: one
for every 5 seconds of the last 2 minutes, so the further apart they
are, the faster it is going. Each dot stays where it was put and
shrinks as it ages; as the oldest goes, a new one appears behind the
plane. The tag gives its flight level with an up or down arrow when it
is climbing or descending; the tag's text is black. A tag sits behind
its plane, joined to it by a short line, placed where it covers
nothing if it can: not another plane, an airport, another tag or a
route line (in that order of importance; the line may stretch to half
again the tag's height to find room). The map is light, with land,
water, rivers, borders, county lines, towns and airports; the further
in you zoom, the more detail. Its projection follows the zoom: Equal
Earth (equal area) for the world, Lambert conformal conic for a
country, azimuthal equidistant for a city, blended in between, so it
is never Mercator.

Planes keep moving between reports, at an even pace. Each report says
where the plane will be a minute from now, and the plane flies
straight there from where it is drawn, never jumping or hurrying; it
turns to each new direction over a couple of seconds. Reports still
come every 15 seconds (or as often as flightwall sends them), each
starting a new leg from wherever the plane is, so a correction is
spread over several reports.

The lines either side of the plane fit each report gradually rather
than at once. In its last minute the flown line keeps pace with the
plane: none of its corners is further from where the reports put the
plane than the plane now is from where it really is, so the newest
part runs alongside the plane, and where a report moved the line, the
minute of line before is lifted to meet it over the next minute, so a
step becomes a slope. Each corner moves over to the reported position
as it ages and is there once a minute old: older flown line shows the
path really flown. The next minute of the line ahead moves over to the
new projection in a minute. The corners are rounded off, so the route
looks flown rather than plotted. With no new report the plane flies on
at its speed and track, up to 90 seconds after the last one; a report
more than 30 km from where the plane is drawn is jumped to. In demo
mode the planes move too, starting again every 10 minutes.

A route's flown part follows the positions flightmap has seen, joined
by great circles where it saw none (from the origin, say). They are
kept in flightmap_tracks.json, so a path survives a restart; a flight
is dropped 24 hours after it landed (or after it was last seen, if it
never was seen landing). With an AeroAPI key, keeping a route shown
(double-click) also asks AeroAPI, once a flight, for where it was before
flightmap saw it: about $0.017 a flight ($0.012 when flightwall already
looked it up), whatever its length, counted toward
aeroapi_monthly_dollars. It is not asked again after a restart, nor
when flightmap's saved path already starts at the origin airport.

Map data: Natural Earth (naturalearthdata.com, public domain), fetched
from its GitHub repository (github.com/nvkelso/natural-earth-vector)
into a "mapdata" folder beside the script, each level of detail the
first time you zoom to it: about 30 MB in all.

Font
----
Adafruit GFX classic 5x7 font, BSD licence, (c) 2012 Adafruit
Industries: the firmware's own font.

Differences from the firmware
-----------------------------
- AeroAPI answers are cached so you aren't billed again for every
  plane on every fetch.
- When AeroAPI returns several flights for a callsign, the one in the
  air is used rather than simply the first.
- Flights cycle every display_cycle_seconds; the firmware only
  redraws after each 30 s fetch.
- Aircraft are listed nearest first.
- The wall layout, flight following and place-name lookup are
  additions.
