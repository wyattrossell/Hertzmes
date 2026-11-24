#!/bin/bash
# Fetches the public map data that devtools/build_basemap.py turns into hertzmes/basemap
# (about 480 MB).   bash devtools/get_basemap_sources.sh <folder>
# Each source goes in a folder of its own.
# Nothing about the user or the project is sent: plain downloads with curl's own name.
D="$1"
mkdir -p "$D/ne" "$D/census" "$D/tiger" "$D/geonames"
get() {  # url, destination
  if [ ! -s "$2" ]; then
    curl -sSL --fail --retry 3 --max-time 600 -o "$2.part" "$1" && mv "$2.part" "$2" || echo "FAILED $1"
  fi
}
NE=https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson
for f in ne_50m_land ne_10m_land ne_50m_lakes ne_10m_lakes ne_10m_lakes_north_america ne_50m_rivers_lake_centerlines \
         ne_10m_rivers_lake_centerlines ne_10m_rivers_north_america ne_10m_urban_areas \
         ne_10m_admin_0_boundary_lines_land ne_10m_admin_1_states_provinces_lines ne_10m_roads; do
  get "$NE/$f.geojson" "$D/ne/$f.geojson"
done
get https://www2.census.gov/geo/tiger/GENZ2023/shp/cb_2023_us_county_5m.zip "$D/census/county_5m.zip"
get https://www2.census.gov/geo/tiger/GENZ2023/shp/cb_2023_us_state_5m.zip "$D/census/state_5m.zip"
get https://download.geonames.org/export/dump/cities1000.zip "$D/geonames/cities1000.zip"
get https://download.geonames.org/export/dump/admin1CodesASCII.txt "$D/geonames/admin1CodesASCII.txt"
for s in 01 02 04 05 06 08 09 10 11 12 13 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 \
         39 40 41 42 44 45 46 47 48 49 50 51 53 54 55 56 72; do
  get "https://www2.census.gov/geo/tiger/TIGER2023/PRISECROADS/tl_2023_${s}_prisecroads.zip" "$D/tiger/prisec_$s.zip"
done
echo DONE
ls -la "$D/ne" "$D/census" "$D/geonames" | head -40
du -sh "$D/tiger"; ls "$D/tiger" | wc -l
