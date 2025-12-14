#Bibliotheken importieren
# GANZ OBEN, noch vor pyplot:
import os
os.environ["MPLBACKEND"] = "Agg"  
import matplotlib
matplotlib.use("Agg")             
import matplotlib.pyplot as plt
import numpy as np

import os, re
import io
import json
import math
import base64
from pathlib import Path
import csv
import arcpy
import folium
import pandas as pd
import matplotlib.pyplot as plt


conda install -n arcgispro-py3 -c conda-forge folium

#Pfade definieren
BASE = Path(r"C:\GIS\NEU_IP_2611")

INP  = BASE / "input"
TMP  = BASE / "temp"
OUT  = BASE / "output"

for p in [INP, TMP, OUT]:
    p.mkdir(parents=True, exist_ok=True)
    
# ETRS89 / UTM Zone 32N = EPSG:25832
CRS = arcpy.SpatialReference(25832)

arcpy.env.overwriteOutput = True
arcpy.env.workspace = str(TMP) #Arbeitsumgebung
arcpy.env.outputCoordinateSystem = CRS #Alle neuen Ergebnisse werden in dem Koordinatensystem gespeichert

# GeoPackage & FileGDB definieren
GPKG = INP / "FS_LN_03_NI_250101.gpkg"   # falls der Name bekannt ist
# GPKG = next(INP.glob("*.gpkg"), None)   # alternativ: erstes GPKG automatisch finden

# Stadtbezirke definieren
stadtbezirke = INP / "stadtbezirke.shp"
sbzname = "STADTBZNAM"
sbznr = "STADTBZNR"
stadt = "Hannover"


def prepare_project_folders(TMP, OUT, stadt):
  # --- Unterordner in TMP anlegen ---
    tmp_dirs = [
        f"daten_{stadt}",
        "verstaedterung",
        "oepnv",
        "15min",
        "gruenflaeche",
        "umweltbelastung"
    ]

    for d in tmp_dirs:
        (TMP / d).mkdir(parents=True, exist_ok=True)

    # --- Unterordner in OUT anlegen ---
    out_dirs = [
        "verstaedterung_ergebnisse",
        "oepnv_ergebnisse",
        "15min_ergebnisse",
        "gruenflaeche_ergebnisse",
        "umweltbelastung_ergebnisse",
        "nachhaltigkeitsindex_gesamt"   
    ]

    for d in out_dirs:
        (OUT / d).mkdir(parents=True, exist_ok=True)

    print("Alle Projektordner wurden erfolgreich angelegt.")
prepare_project_folders(TMP, OUT, stadt)

#Alle Daten auf Stadtbezirke zuschneiden
def cut_all(stadtbezirke):
    """Schneidet alle Vektordaten (Shapefiles & GPKG-Layer) auf Stadtbezirke zu."""
    import arcpy, os
    from pathlib import Path

    gpkg = GPKG
    out_dir = TMP / f"daten_{stadt}"   
    out_gdb = out_dir / "cut.gdb"
    arcpy.env.overwriteOutput = True

    # Zielordner & GDB vorbereiten
    if not arcpy.Exists(str(out_gdb)):
        arcpy.management.CreateFileGDB(str(out_dir), "cut.gdb")

    # Shapefiles im Input
    arcpy.env.workspace = str(INP)
    for f in arcpy.ListFeatureClasses() or []:
        if not f.lower().endswith(".tif"):
            out_path = out_dir / f"{Path(f).stem}_cut.shp"
            arcpy.analysis.Clip(f, stadtbezirke, str(out_path))

   # --- Layer im GeoPackage ---
    if gpkg.exists():
        arcpy.env.workspace = str(gpkg)
        for f in arcpy.ListFeatureClasses() or []:
            out_name = f"{f.replace('.', '_')}_cut"
            arcpy.analysis.Clip(f, stadtbezirke, str(out_gdb / out_name))

cut_all(str(stadtbezirke))

# Wohngebäude erstellen + mit Bezirken anreichern (sbzname/sbznr)
BASE_DIR = TMP / f"daten_{stadt}"
CUT_GDB  = BASE_DIR / "cut.gdb"

# --- Quellen & Ziele ---
bld_shp = BASE_DIR / "gebaeude-ni_cut.shp"
if not arcpy.Exists(str(bld_shp)):
    cand = sorted(BASE_DIR.glob("*gebaeude*_*cut*.shp"))
    if not cand: raise RuntimeError(f"Kein Gebäude-Shapefile in {BASE_DIR} gefunden.")
    bld_shp = cand[0]

res_fc  = str(CUT_GDB / "main_ln_wohnnutzung_cut")
if not arcpy.Exists(res_fc): raise RuntimeError(f"Wohnnutzung fehlt: {res_fc}")

WOHN_OUT = str(BASE_DIR / "wohngebaeude.shp")
OUT_SHP  = str(BASE_DIR / "wohngebaeude_mit_bezirk.shp")
BEZ_FC   = str(stadtbezirke)

# --- 1) Gebäude in Wohnnutzung auswählen -> wohngebaeude.shp ---
for l in ("_bld_tmp","_res_tmp"):
    if arcpy.Exists(l): arcpy.management.Delete(l)
if arcpy.Exists(WOHN_OUT): arcpy.management.Delete(WOHN_OUT)

arcpy.management.MakeFeatureLayer(str(bld_shp), "_bld_tmp")
arcpy.management.MakeFeatureLayer(res_fc,        "_res_tmp")
arcpy.management.SelectLayerByLocation(
    "_bld_tmp", "HAVE_THEIR_CENTER_IN", "_res_tmp", selection_type="NEW_SELECTION"
)

cnt = int(arcpy.management.GetCount("_bld_tmp")[0])
if cnt == 0:
    arcpy.management.Delete("_bld_tmp"); arcpy.management.Delete("_res_tmp")
    raise RuntimeError("Keine Gebäude innerhalb der Wohnnutzung gefunden.")
arcpy.management.CopyFeatures("_bld_tmp", WOHN_OUT)
arcpy.management.Delete("_bld_tmp"); arcpy.management.Delete("_res_tmp")
print(f"✅ Wohngebäude erstellt: {WOHN_OUT} (n={cnt})")

# --- 2) Wohngebäude ∩ Stadtbezirke -> wohngebaeude_mit_bezirk.shp ---
for p in [WOHN_OUT, BEZ_FC]:
    if not arcpy.Exists(p): raise RuntimeError(f"Fehlt: {p}")
if arcpy.Exists(OUT_SHP): arcpy.management.Delete(OUT_SHP)

tmp_inter = arcpy.CreateUniqueName("_wohn_x_bez", str(BASE_DIR))
arcpy.analysis.Intersect([[WOHN_OUT,1], [BEZ_FC,1]], tmp_inter, "ALL")
arcpy.management.CopyFeatures(tmp_inter, OUT_SHP)
try: arcpy.management.Delete(tmp_inter)
except: pass

# --- 3) sbzname/sbznr anhängen (robust gegen Feldkürzungen) ---
flds = {f.name.lower(): f.name for f in arcpy.ListFields(OUT_SHP)}
def _find(out_map, wanted):
    w = wanted.lower()
    if w in out_map: return out_map[w]
    for k,v in out_map.items():
        if k.endswith(w): return v
    for k,v in out_map.items():
        if w in k: return v
    return None

src_name = _find(flds, sbzname)  # z.B. STADTBZNAM
src_nr   = _find(flds, sbznr)    # z.B. STADTBZNR
if not src_name or not src_nr:
    raise RuntimeError(f"Bezirksfelder im Intersect nicht gefunden: {sbzname}/{sbznr}")

if "sbzname" not in flds: arcpy.management.AddField(OUT_SHP, "sbzname", "TEXT", field_length=128)
if "sbznr"   not in flds:
    nr_type = next(f for f in arcpy.ListFields(OUT_SHP) if f.name == src_nr).type
    arcpy.management.AddField(OUT_SHP, "sbznr", "TEXT" if nr_type in ("String","Text") else "LONG", field_length=32)

with arcpy.da.UpdateCursor(OUT_SHP, [src_name, src_nr, "sbzname", "sbznr"]) as cur:
    for n, nr, _, _ in cur:
        cur.updateRow([n, nr, n, nr])

print(f"✅ Intersect & Felder fertig: {OUT_SHP} (sbzname/sbznr hinzugefügt)")


## Wohngebäude für spätere Kartendarstellung
def build_wohngebaeude_gesamt(TMP, stadt,
                               in_name="wohngebaeude.shp",
                               out_name="wohngebaeude_gesamt.shp"):
    """
    Nimmt wohngebaeude.shp in TMP/daten_{stadt},
    fasst alle Gebäude zu EINEM Objekt zusammen
    und speichert das Ergebnis wieder in TMP/daten_{stadt}.

    Parameter:
      TMP      - Basisordner (Pfad oder String)
      stadt    - Stadtname, z.B. "Leipzig"
      in_name  - Eingangs-Shapefile (Standard: wohngebaeude.shp)
      out_name - Ausgabe-Shapefile (Standard: wohngebaeude_gesamt.shp)
    """

    arcpy.env.overwriteOutput = True

    TMP = Path(TMP)
    bld_dir = TMP / f"daten_{stadt}"
    in_fc = str(bld_dir / in_name)
    out_fc = str(bld_dir / out_name)

    if not arcpy.Exists(in_fc):
        raise RuntimeError(f"Eingangs-Featureclass fehlt: {in_fc}")

    # Falls Ziel schon existiert, löschen
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)

    # Alle Features in EIN Objekt zusammenfassen (Multi-Part-Polygon)
    # Keine Dissolve-Felder -> alles wird zu einem Feature aufgelöst
    arcpy.management.Dissolve(
        in_features=in_fc,
        out_feature_class=out_fc,
        dissolve_field=None,
        multi_part="MULTI_PART",
        unsplit_lines="DISSOLVE_LINES"
    )

    print(f"Wohngebäude-Gesamtobjekt erstellt: {out_fc}")
    return out_fc
gesamt_fc = build_wohngebaeude_gesamt(TMP, stadt)


# Wegenetz aus OSM-Straßen (Shapefile ODER FC in cut.gdb) -> temp/daten_<stadt>
arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

BASE_DIR = TMP / f"daten_{stadt}"
CUT_GDB  = BASE_DIR / "cut.gdb"

# --- FD robust anlegen (verhindert 999999 bei 'Unknown' SR) ---
def ensure_feature_dataset(gdb_path, fd_name, sr_hint=None):
    # GDB sicherstellen
    if not arcpy.Exists(gdb_path):
        arcpy.management.CreateFileGDB(os.path.dirname(gdb_path), os.path.splitext(os.path.basename(gdb_path))[0])

    fd_path = os.path.join(gdb_path, fd_name)
    if arcpy.Exists(fd_path):
        return fd_path  # schon da

    # SR bestimmen: Hint -> env -> Fallback 25832
    sr = sr_hint
    try:
        if sr is None or getattr(sr, "name", "") in ("", "Unknown") or getattr(sr, "factoryCode", 0) in (0, None):
            sr = arcpy.env.outputCoordinateSystem
        if sr is None or getattr(sr, "name", "") in ("", "Unknown") or getattr(sr, "factoryCode", 0) in (0, None):
            sr = arcpy.SpatialReference(25832)  # Fallback
    except Exception:
        sr = arcpy.SpatialReference(25832)

    arcpy.management.CreateFeatureDataset(gdb_path, fd_name, sr)
    return fd_path

# ---------------------------
# Helfer: Cleanup (ND/Locks)
# ---------------------------
def _remove_map_layers(target_paths_or_names):
    try:
        aprx = arcpy.mp.ArcGISProject("CURRENT")
        for m in aprx.listMaps():
            for lyr in m.listLayers():
                ds = (getattr(lyr, "dataSource", "") or "").lower()
                nm = (getattr(lyr, "name", "") or "").lower()
                for t in target_paths_or_names:
                    t_low = str(t).lower()
                    if ds == t_low or nm == t_low or (t_low in ds):
                        m.removeLayer(lyr)
        try: aprx.save()
        except: pass
    except: pass

def cleanup_nd_and_edges(gdb, fd_name, nd_name, edge_names):
    fd_path = str(Path(gdb) / fd_name)
    nd_path = str(Path(fd_path) / nd_name)

    _remove_map_layers([nd_path, nd_name] + [str(Path(fd_path)/e) for e in edge_names] + edge_names)

    if arcpy.Exists(nd_path):
        try:
            arcpy.management.Delete(nd_path)
        except arcpy.ExecuteError:
            try: arcpy.management.ClearWorkspaceCache()
            except: pass
            arcpy.management.Delete(nd_path)

    if arcpy.Exists(fd_path):
        for dp, dn, names in arcpy.da.Walk(fd_path, datatype=["FeatureClass","Table","NetworkDataset"]):
            for nm in names:
                if nm.lower().startswith(nd_name.lower() + "_"):
                    try: arcpy.management.Delete(str(Path(dp)/nm))
                    except: pass

    for e in edge_names:
        p = str(Path(fd_path) / e)
        if arcpy.Exists(p):
            try:
                arcpy.management.Delete(p)
            except arcpy.ExecuteError:
                tmp = arcpy.CreateUniqueName(e + "_unlock", fd_path)
                arcpy.management.CopyFeatures(p, tmp)
                try: arcpy.management.ClearWorkspaceCache()
                except: pass
                arcpy.management.Delete(p)
                try: arcpy.management.Delete(tmp)
                except: pass

    try: arcpy.management.ClearWorkspaceCache()
    except: pass

# 1) Quelle finden
roads_shp = next((p for p in BASE_DIR.glob("*roads*_*cut*.shp")), None)
if roads_shp and arcpy.Exists(str(roads_shp)):
    clip_roads = str(roads_shp)
else:
    if not arcpy.Exists(str(CUT_GDB)):
        raise RuntimeError(f"Weder Straßen-Shapefile noch cut.gdb gefunden in: {BASE_DIR}")
    arcpy.env.workspace = str(CUT_GDB)
    fcs = arcpy.ListFeatureClasses() or []
    cand = [fc for fc in fcs if "roads" in fc.lower()]
    if not cand:
        raise RuntimeError(f"Keine 'roads'-FeatureClass in {CUT_GDB}. Gefunden: {fcs}")
    clip_roads = str(CUT_GDB / cand[0])

# 2) Ziel vorbereiten
ZIEL_GDB     = BASE_DIR / "wegenetz.gdb"
FD_NAME      = "wegenetz_fd"
EDGES_FC     = "wegenetz_edges"           # roh
EDGES_CLEAN  = "wegenetz_edges_clean"     # bereinigt
ND_NAME      = "wegenetz_ND"
EXCLUDE_CODES = [5111, 5112, 5113, 5131, 5132, 5133]
LENGTH_FIELD  = "Meters"

if not arcpy.Exists(str(ZIEL_GDB)):
    arcpy.management.CreateFileGDB(str(ZIEL_GDB.parent), ZIEL_GDB.stem)

# --- Cleanup vor Neuaufbau ---
cleanup_nd_and_edges(str(ZIEL_GDB), FD_NAME, ND_NAME, [EDGES_FC, EDGES_CLEAN])

# --- FD robust anlegen (mit SR-Fallback) ---
sr_source = arcpy.Describe(clip_roads).spatialReference
fd_path = ensure_feature_dataset(str(ZIEL_GDB), FD_NAME, sr_hint=sr_source)
print(f"✅ FD bereit: {fd_path} | SR={arcpy.Describe(fd_path).spatialReference.name}")

# 3) WHERE: code NOT IN (...)
CODE_FIELD = "code"
fields_lower = {f.name.lower(): f for f in arcpy.ListFields(clip_roads)}
if CODE_FIELD.lower() not in fields_lower:
    raise RuntimeError(f"Feld '{CODE_FIELD}' fehlt in {clip_roads}. Felder: {list(fields_lower)}")
code_f = fields_lower[CODE_FIELD.lower()]
if code_f.type in ("String", "Text"):
    not_in_vals = ",".join(f"'{v}'" for v in EXCLUDE_CODES)
else:
    not_in_vals = ",".join(str(int(v)) for v in EXCLUDE_CODES)
wc = f"{arcpy.AddFieldDelimiters(clip_roads, code_f.name)} NOT IN ({not_in_vals})"

# 4) Kanten schreiben (roh)
edges_path = str(Path(fd_path) / EDGES_FC)
if arcpy.Exists(edges_path):
    arcpy.management.Delete(edges_path)
arcpy.conversion.FeatureClassToFeatureClass(clip_roads, fd_path, EDGES_FC, wc)
print(f"✅ Wegenetz-Kanten (roh) erstellt: {edges_path}")

# 5) Bereinigung: Repair -> Integrate -> Planarisieren -> DeleteIdentical
arcpy.management.RepairGeometry(edges_path, "DELETE_NULL")
arcpy.management.Integrate([edges_path], "0.5 Meters")  # ggf. 1 m testen

tmp_plan = str(Path(fd_path) / "_tmp_planar")
if arcpy.Exists(tmp_plan): arcpy.management.Delete(tmp_plan)
arcpy.management.FeatureToLine(edges_path, tmp_plan)

edges_clean_path = str(Path(fd_path) / EDGES_CLEAN)
if arcpy.Exists(edges_clean_path): arcpy.management.Delete(edges_clean_path)
arcpy.management.CopyFeatures(tmp_plan, edges_clean_path)
arcpy.management.DeleteIdentical(edges_clean_path, ["SHAPE"])
try: arcpy.management.Delete(tmp_plan)
except: pass

# Länge (Meters) auf EDGES_CLEAN
if LENGTH_FIELD not in [f.name for f in arcpy.ListFields(edges_clean_path)]:
    arcpy.management.AddField(edges_clean_path, LENGTH_FIELD, "DOUBLE")
arcpy.management.CalculateGeometryAttributes(
    edges_clean_path, [[LENGTH_FIELD, "LENGTH_GEODESIC"]], length_unit="METERS"
)
print(f"✅ Wegenetz-Kanten (clean) erstellt: {edges_clean_path}")

# 6) Network Dataset aus EDGES_CLEAN
try:
    arcpy.CheckOutExtension("network")
    nd_path = str(Path(fd_path) / ND_NAME)
    if arcpy.Exists(nd_path):
        arcpy.management.Delete(nd_path)
    arcpy.na.CreateNetworkDataset(fd_path, ND_NAME, [[EDGES_CLEAN, "EDGE"]])
    arcpy.na.BuildNetwork(nd_path)
    print(f"✅ Network Dataset gebaut: {nd_path}")
except Exception as e:
    arcpy.AddWarning(f"ND-Erstellung optional: {e}")
finally:
    try: arcpy.CheckInExtension("network")
    except: pass


# OSM-POI-Polygone in Punkte
# --- Verzeichnisse/GDBs (15min) ---
F_15 = TMP / "15min"
ZIEL_GDB = F_15 / "ziel_15min.gdb"
for p in [F_15]:
    p.mkdir(parents=True, exist_ok=True)
if not arcpy.Exists(str(ZIEL_GDB)):
    arcpy.management.CreateFileGDB(str(F_15), "ziel_15min.gdb")
TEMP_GDB = F_15 / "temp_15min.gdb"
if not arcpy.Exists(str(TEMP_GDB)):
    arcpy.management.CreateFileGDB(str(F_15), "temp_15min.gdb")

# --- Eingabe: OSM-POI-Polygone (…_pois_a_…_cut.shp) ---
IN_POLY = TMP / f"daten_{stadt}" / "gis_osm_pois_a_free_1_cut.shp"   # aus deinem Screenshot
if not arcpy.Exists(str(IN_POLY)):
    raise RuntimeError(f"Eingabe fehlt: {IN_POLY}")

NAME_FIELD = "name"
CODE_FIELD = "code"
DEDUP_BY_BOTH = False  # True → pro (Name, Code)

# 1) Schwerpunktpunkte (Attribute bleiben erhalten)
tmp_points = arcpy.CreateUniqueName("_tmp_pois_a_pts", str(TEMP_GDB))
arcpy.management.FeatureToPoint(str(IN_POLY), tmp_points, "INSIDE")

code_obj = next(f for f in arcpy.ListFields(tmp_points) if f.name.lower()==CODE_FIELD.lower())
code_is_text = code_obj.type in ("String","Text")

# 2) Aggregation (Modus des Codes)
from collections import defaultdict, Counter
bucket = defaultdict(list)
with arcpy.da.SearchCursor(tmp_points, [NAME_FIELD, CODE_FIELD, "SHAPE@XY"]) as cur:
    for nm, cd, xy in cur:
        key = (nm, cd) if DEDUP_BY_BOTH else nm
        bucket[key].append((xy[0], xy[1], cd))

def pick_mode(codes):
    cnt = Counter(codes); maxf = max(cnt.values()) if codes else 0
    cands = [c for c,n in cnt.items() if n==maxf]
    if code_is_text:
        return sorted([("" if c is None else str(c)) for c in cands])[0] if cands else None
    else:
        def num(v):
            try: return int(v)
            except: return 10**18
        return sorted(cands, key=num)[0] if cands else None

recs = []
for key, rows in bucket.items():
    xs = [r[0] for r in rows]; ys=[r[1] for r in rows]
    mode = pick_mode([r[2] for r in rows])
    name_val = key[0] if DEDUP_BY_BOTH else key
    recs.append((name_val, mode, (sum(xs)/len(xs), sum(ys)/len(ys))))

# 3) Ausgabe-FC in ziel_15min.gdb
OUT_NAME = "pois_a_cut_points"
OUT_FC = str(ZIEL_GDB / OUT_NAME)
if arcpy.Exists(OUT_FC): arcpy.management.Delete(OUT_FC)
arcpy.management.CreateFeatureclass(str(ZIEL_GDB), OUT_NAME, "POINT",
                                   spatial_reference=arcpy.Describe(str(IN_POLY)).spatialReference)
arcpy.management.AddField(OUT_FC, NAME_FIELD, "TEXT")
arcpy.management.AddField(OUT_FC, CODE_FIELD, "TEXT" if code_is_text else "LONG")
with arcpy.da.InsertCursor(OUT_FC, [NAME_FIELD, CODE_FIELD, "SHAPE@XY"]) as ic:
    for name_val, code_val, xy in recs:
        ic.insertRow((name_val, code_val, xy))

# Aufräumen
try: arcpy.management.Delete(tmp_points)
except: pass

print(f"✅ {OUT_FC} erstellt ({len(recs)} Punkte).")

# --- Pfade/GDBs ---
F_15 = TMP / "15min"
ZIEL_GDB = F_15 / "ziel_15min.gdb"
for p in [F_15]:
    p.mkdir(parents=True, exist_ok=True)
if not arcpy.Exists(str(ZIEL_GDB)):
    arcpy.management.CreateFileGDB(str(F_15), "ziel_15min.gdb")

# Quellen (aus deiner Struktur/Screenshots)
POIS_PTS  = TMP / f"daten_{stadt}" / "gis_osm_pois_free_1_cut.shp"   # Punkt-POIs
POIS_A_PTS = ZIEL_GDB / "pois_a_cut_points"                           # aus Block A (Polygone→Punkte)

for p in [POIS_PTS, POIS_A_PTS]:
    if not arcpy.Exists(str(p)):
        raise RuntimeError(f"Fehlt: {p}")

CODE_FIELD = "code"

# Gruppen-Definition (nur Beispiel – anpassen falls nötig)
GROUPS = {
    "gesundheit_1_1": [2101],
    "gesundheit_1_2": [2111, 2120, 2121],
    "freizeit_2_1":   [2201, 2202, 2722, 2203],
    "freizeit_2_2":   [2205],
    "freizeit_2_3":   [2252, 2251],
    "freizeit_2_4":   [2253],
    "freizeit_2_5":   [2301, 2303, 2304, 2306],
    "versorgung_3":   [2501, 2504, 2511],
    "bildung_4_1":    [2082],
    "bildung_4_2":    [2083],
    "bildung_4_3":    [2081, 2084],
}

def has_field(fc, fld):
    return any(f.name.lower() == fld.lower() for f in arcpy.ListFields(fc))

def in_clause(fc, field, values):
    fld = next(f for f in arcpy.ListFields(fc) if f.name.lower()==field.lower())
    if fld.type in ("String","Text"):
        vals = ",".join(f"'{v}'" for v in values)
    else:
        vals = ",".join(str(int(v)) for v in values)
    return f"{arcpy.AddFieldDelimiters(fc, fld.name)} IN ({vals})"

# WICHTIG: Wir erzeugen je Gruppe nur noch **gefilterte Selektionen** und mergen diese.
for grp_name, codes in GROUPS.items():
    out_name = arcpy.ValidateTableName(grp_name, str(ZIEL_GDB))
    out_fc   = str(ZIEL_GDB / out_name)
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)

    tmp_parts = []  # gesammelte gefilterte Teil-Outputs

    # 1) aus OSM-Punkt-POIs (Shapefile)
    src = str(POIS_PTS)
    if has_field(src, CODE_FIELD):
        wc = in_clause(src, CODE_FIELD, codes)
        sel_fc = arcpy.CreateUniqueName(f"sel_{out_name}_pts", str(TEMP_GDB))
        arcpy.analysis.Select(src, sel_fc, wc)
        if int(arcpy.management.GetCount(sel_fc)[0]) > 0:
            tmp_parts.append(sel_fc)
        else:
            arcpy.management.Delete(sel_fc)

    # 2) aus Polygone→Punkte (Block A)
    src = str(POIS_A_PTS)
    if has_field(src, CODE_FIELD):
        wc = in_clause(src, CODE_FIELD, codes)
        sel_fc = arcpy.CreateUniqueName(f"sel_{out_name}_a_pts", str(TEMP_GDB))
        arcpy.analysis.Select(src, sel_fc, wc)
        if int(arcpy.management.GetCount(sel_fc)[0]) > 0:
            tmp_parts.append(sel_fc)
        else:
            arcpy.management.Delete(sel_fc)

    # Falls gar nichts passt → leere FC mit passendem Schema anlegen
    if not tmp_parts:
        # Schema von POIS_PTS übernehmen
        arcpy.conversion.FeatureClassToFeatureClass(str(POIS_PTS), str(ZIEL_GDB), out_name, "1=0")
        print(f"⚠️ {out_name}: keine Treffer (Codes={codes}) – leere FC erstellt.")
        continue

    # Ausgabe erzeugen: Merge der passenden, **bereits gefilterten** Teile
    if len(tmp_parts) == 1:
        arcpy.management.CopyFeatures(tmp_parts[0], out_fc)
    else:
        arcpy.management.Merge(tmp_parts, out_fc)

    # temporäre Selektionen wegräumen
    for t in tmp_parts:
        try: arcpy.management.Delete(t)
        except: pass

    print(f"✅ {out_name}: {int(arcpy.management.GetCount(out_fc)[0])} Punkte (Codes={codes}) → {out_fc}")


#Schwimmbadpunkte löschen (nur mit Namen offiziell)
TARGET_FC = str(ZIEL_GDB / "freizeit_2_4")
NAME_FIELD = "name"

if not arcpy.Exists(TARGET_FC):
    raise RuntimeError(f"'{TARGET_FC}' existiert nicht.")

tmp = "_tmp_sel_freizeit_2_4"
if arcpy.Exists(tmp): arcpy.management.Delete(tmp)
arcpy.management.MakeFeatureLayer(TARGET_FC, tmp)
fld = arcpy.AddFieldDelimiters(TARGET_FC, NAME_FIELD)
sql = f"{fld} IS NULL OR {fld} = ''"
arcpy.management.SelectLayerByAttribute(tmp, "NEW_SELECTION", sql)
cnt = int(arcpy.management.GetCount(tmp)[0])
if cnt: arcpy.management.DeleteFeatures(tmp); print(f"{cnt} ohne Namen gelöscht.")
else:   print("Keine namenlosen Punkte.")
arcpy.management.Delete(tmp)


# Wegenetz liegt in TMP/daten_<stadt>/wegenetz.gdb
FD_NAME="wegenetz_fd"; EDGES_FC="wegenetz_edges_clean"; NODES_FC="wegenetz_nodes"; SNAP_TOL="100 Meters"
WZ_GDB = TMP / f"daten_{stadt}" / "wegenetz.gdb"
fd_path = str(WZ_GDB / FD_NAME)
edges_fc = str(Path(fd_path) / EDGES_FC)
nodes_fc = str(Path(fd_path) / NODES_FC)

if not arcpy.Exists(edges_fc):
    raise RuntimeError(f"Wegenetz-Kanten nicht gefunden: {edges_fc}")
if not arcpy.Exists(fd_path):
    arcpy.management.CreateFeatureDataset(str(WZ_GDB), FD_NAME, arcpy.Describe(edges_fc).spatialReference)

if arcpy.Exists(nodes_fc):
    try:
        aprx = arcpy.mp.ArcGISProject("CURRENT")
        for m in aprx.listMaps():
            for lyr in m.listLayers():
                if getattr(lyr, "dataSource", "").lower()==nodes_fc.lower():
                    m.removeLayer(lyr)
        try: aprx.save()
        except: pass
    except: pass
    arcpy.management.Delete(nodes_fc)

arcpy.management.FeatureVerticesToPoints(edges_fc, nodes_fc, "ALL")
arcpy.management.DeleteIdentical(nodes_fc, ["SHAPE"])
print(f"✅ Knoten erstellt: {nodes_fc}")

# Ziel-Punktlayer einsammeln (15min-Gruppen)
prefixes=("gesundheit_","freizeit_","versorgung_","bildung_")
targets=[]
for dp, dn, fcs in arcpy.da.Walk(str(ZIEL_GDB), datatype="FeatureClass"):
    for fc in fcs:
        p=os.path.join(dp,fc)
        if arcpy.Describe(p).shapeType.upper()=="POINT" and fc.lower().startswith(prefixes):
            targets.append(p)
if not targets: raise RuntimeError("Keine Gruppen-Punktlayer gefunden.")

snap_env=[[nodes_fc,"VERTEX",SNAP_TOL],[edges_fc,"EDGE",SNAP_TOL]]
for fc in targets:
    cnt=int(arcpy.management.GetCount(fc)[0])
    arcpy.edit.Snap(fc, snap_env)
    print(f"✅ Gesnapped: {fc} (n={cnt})")


FD_NAME="wegenetz_fd"; ND_NAME="wegenetz_ND"; EDGES_FC="wegenetz_edges_clean"
WZ_GDB = TMP / f"daten_{stadt}" / "wegenetz.gdb"
fd_path = str(WZ_GDB / FD_NAME)
nd_path = str(Path(fd_path) / ND_NAME)
edges_fc = str(Path(fd_path) / EDGES_FC)
if not arcpy.Exists(nd_path):  raise RuntimeError(f"ND fehlt: {nd_path}")
if not arcpy.Exists(edges_fc): raise RuntimeError(f"Edges fehlen: {edges_fc}")

GROUP_TO_MODE = {
    "gesundheit_1_1":"walk","gesundheit_1_2":"walk",
    "freizeit_2_1":"bike","freizeit_2_2":"walk","freizeit_2_3":"walk","freizeit_2_4":"bike","freizeit_2_5":"walk",
    "versorgung_3":"walk","bildung_4_1":"walk","bildung_4_2":"walk","bildung_4_3":"bike",
}
MODE_BREAK_M={"walk":1250,"bike":3500}; SEARCH_TOL="100 Meters"

def pick_impedance_attr(nd):
    d=arcpy.Describe(nd)
    try: cost=[a.name for a in d.attributes if a.usageType.lower()=="cost"]
    except: cost=[]
    if not cost: raise RuntimeError("Kein Kostenattribut im ND.")
    for pref in ("Meters","Length"):
        if pref in cost: return pref
    return cost[0]

def add_facilities(sa_layer, facilities_fc, edge_source_name):
    classes=arcpy.na.GetNAClassNames(sa_layer)
    fac=classes["Facilities"]
    sc=[[edge_source_name,"SHAPE"]]
    fm=None
    if any(f.name.lower()=="name" for f in arcpy.ListFields(facilities_fc)):
        fm=arcpy.na.NAClassFieldMappings(sa_layer, fac)
        try: fm["Name"].mappedFieldName="name"
        except: fm=None
    arcpy.na.AddLocations(sa_layer, fac, facilities_fc,
                          field_mappings=fm, search_tolerance=SEARCH_TOL,
                          search_criteria=sc, append="CLEAR",
                          exclude_restricted_elements="EXCLUDE",
                          snap_to_position_along_network="SNAP")

def export_sa(sa_layer, out_name):
    classes=arcpy.na.GetNAClassNames(sa_layer)
    poly=classes.get("SAPolygons") or classes.get("SA Polygons")
    sub=f"{sa_layer}\\{poly}"
    if not arcpy.Exists(sub): return None
    out=str(ZIEL_GDB / arcpy.ValidateTableName(out_name, str(ZIEL_GDB)))
    if arcpy.Exists(out): arcpy.management.Delete(out)
    arcpy.management.CopyFeatures(sub, out)
    return out

imp=pick_impedance_attr(nd_path)
arcpy.CheckOutExtension("network")
results=[]
try:
    for grp, mode in GROUP_TO_MODE.items():
        facilities=str(ZIEL_GDB / grp)
        if not arcpy.Exists(facilities):
            arcpy.AddWarning(f"Gruppe fehlt: {facilities}"); continue
        brk=MODE_BREAK_M[mode]
        sa_name=f"SA_{grp}_{mode}_{brk}m"
        sa=arcpy.na.MakeServiceAreaLayer(nd_path, sa_name, imp, "TRAVEL_FROM",
                                         default_break_values=str(brk),
                                         polygon_type="DETAILED_POLYS",
                                         merge="MERGE", nesting_type="RINGS",
                                         line_type="NO_LINES", overlap="OVERLAP", split="SPLIT").getOutput(0)
        add_facilities(sa, facilities, EDGES_FC)
        arcpy.na.Solve(sa)
        out=export_sa(sa, sa_name)
        if out:
            print(f"✅ {sa_name} → {out}")
            results.append(out)
finally:
    try: arcpy.CheckInExtension("network")
    except: pass


MODE_SUFFIXES = ["_walk_1250m","_bike_3500m"]
arcpy.env.workspace = str(ZIEL_GDB)
sa_fcs=[]
for dp,dn,fcs in arcpy.da.Walk(str(ZIEL_GDB), datatype="FeatureClass"):
    for fc in fcs:
        if any(fc.endswith(s) for s in MODE_SUFFIXES):
            p=os.path.join(dp,fc)
            if arcpy.Describe(p).shapeType.upper()=="POLYGON":
                sa_fcs.append(p)
if not sa_fcs: raise RuntimeError("Keine SA-Polygone gefunden.")

# Dissolve jeweils
diss=[]
for src in sa_fcs:
    out=arcpy.CreateUniqueName(f"_diss_{Path(src).stem}", str(ZIEL_GDB))
    arcpy.management.Dissolve(src, out); diss.append(out)

# Union
union_fc=arcpy.CreateUniqueName("_sa_union", str(ZIEL_GDB))
arcpy.analysis.Union(diss, union_fc, "ONLY_FID")

fid_fields=[f.name for f in arcpy.ListFields(union_fc) if f.name.upper().startswith("FID_")]
count_field="cover_count"
if count_field not in [f.name for f in arcpy.ListFields(union_fc)]:
    arcpy.management.AddField(union_fc, count_field, "SHORT")
with arcpy.da.UpdateCursor(union_fc, fid_fields+[count_field]) as cur:
    for row in cur:
        row[-1]=sum(1 for v in row[:-1] if v is not None and int(v)!=-1)
        cur.updateRow(row)

N=len(sa_fcs)
def sel_diss(where, name):
    out=str(ZIEL_GDB / name)
    if arcpy.Exists(out): arcpy.management.Delete(out)
    sel=arcpy.CreateUniqueName(f"_{name}_sel", str(ZIEL_GDB))
    arcpy.analysis.Select(union_fc, sel, where)
    if int(arcpy.management.GetCount(sel)[0])==0:
        arcpy.management.Delete(sel); print(f"⚠️ leer: {name}"); return None
    arcpy.management.Dissolve(sel, out); arcpy.management.Delete(sel); print(f"✅ {out}")
    return out

SA_ALL  = sel_diss(f"{count_field} = {N}",   "sa_overlap_alle")
SA_B1   = sel_diss(f"{count_field} = {N-1}", "sa_overlap_alle_bis_1")
SA_B2   = sel_diss(f"{count_field} = {N-2}", "sa_overlap_alle_bis_2")

for t in diss+[union_fc]:
    if arcpy.Exists(t): arcpy.management.Delete(t)


#Zuordnung Wohngebaeude zu Zonen 1, 2 oder 3
import arcpy
from pathlib import Path

arcpy.env.overwriteOutput = True

BASE_DIR = TMP / f"daten_{stadt}"
ZIEL_GDB = TMP / "15min" / "ziel_15min.gdb"

SRC_FC = str(BASE_DIR / "wohngebaeude_mit_bezirk.shp")
DST_FC = str(Path(ZIEL_GDB) / "wohngebaeude_15min")

# --- 1) Verfügbare Featureclasses in der GDB inspizieren
arcpy.env.workspace = str(ZIEL_GDB)
fcs = [fc for fc in arcpy.ListFeatureClasses()]  # zur Kontrolle
print("In ziel_15min.gdb gefunden:", fcs)

# --- 2) Erwartete Namen robust auflösen
def pick_fc(preferred_names):
    # zuerst exakte Namen testen
    for name in preferred_names:
        p = str(Path(ZIEL_GDB) / name)
        if arcpy.Exists(p):
            return p
    # ansonsten fuzzy: alles klein vergleichen
    fcs_lower = {fc.lower(): fc for fc in fcs}
    for name in preferred_names:
        key = name.lower()
        if key in fcs_lower:
            return str(Path(ZIEL_GDB) / fcs_lower[key])
    raise RuntimeError(f"Kein passendes FeatureClass gefunden für {preferred_names}")

SA_ALL = pick_fc(["sa_overlap_alle"])
SA_B1  = pick_fc(["sa_overlap_alle_bis_1", "sa_overlap_alle_1", "sa_overlap_bis_1"])
SA_B2  = pick_fc(["sa_overlap_alle_bis_2", "sa_overlap_bis_2"])

# --- 3) Kopie erzeugen
if arcpy.Exists(DST_FC):
    arcpy.management.Delete(DST_FC)
arcpy.management.CopyFeatures(SRC_FC, DST_FC)

# --- Helpers
def ensure_short_flag(fc, field_name):
    if field_name not in [f.name for f in arcpy.ListFields(fc)]:
        arcpy.management.AddField(fc, field_name, "SHORT")
    arcpy.management.CalculateField(fc, field_name, "0", "PYTHON3")

def set_flag_center_in(fc, field_name, zone_fc):
    lyr = "_tmp_wohn_flag"
    if arcpy.Exists(lyr):
        arcpy.management.Delete(lyr)
    arcpy.management.MakeFeatureLayer(fc, lyr)
    arcpy.management.SelectLayerByLocation(
        in_layer=lyr,
        overlap_type="HAVE_THEIR_CENTER_IN",  # ggf. "INTERSECT"
        select_features=zone_fc,
        selection_type="NEW_SELECTION"
    )
    arcpy.management.CalculateField(lyr, field_name, "1", "PYTHON3")
    cnt = int(arcpy.management.GetCount(lyr)[0])
    arcpy.management.Delete(lyr)
    return cnt

# --- 4) Felder anlegen & setzen
ensure_short_flag(DST_FC, "zone_alle")
ensure_short_flag(DST_FC, "zone_alle_bis1")
ensure_short_flag(DST_FC, "zone_alle_bis2")

c_all = set_flag_center_in(DST_FC, "zone_alle",      SA_ALL)
c_b1  = set_flag_center_in(DST_FC, "zone_alle_bis1", SA_B1)
c_b2  = set_flag_center_in(DST_FC, "zone_alle_bis2", SA_B2)

print(f"✅ wohngebaeude_15min: {DST_FC}")
print(f"✅ zone_alle = 1 für {c_all}")
print(f"✅ zone_alle_bis1 = 1 für {c_b1}")
print(f"✅ zone_alle_bis2 = 1 für {c_b2}")


import arcpy, os, csv
from pathlib import Path

arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

# =========================
# Pfade (wie bei dir üblich)
# =========================
BASE_DIR = TMP / f"daten_{stadt}"
ZIEL_GDB = TMP / "15min" / "ziel_15min.gdb"

ERG_DIR = OUT / "15min_ergebnisse"
ERG_DIR.mkdir(parents=True, exist_ok=True)

# Quellen
def pick_districts_file(base_dir: Path) -> str:
    for name in ("stadtbezirke.shp", "stadtbezirke_cut.shp"):
        p = base_dir / name
        if p.exists():
            return str(p)
    raise RuntimeError("Keine 'stadtbezirke*.shp' im daten_{stadt}-Ordner gefunden.")

DISTRICTS_SRC = pick_districts_file(BASE_DIR)
WOHN_FC       = str(Path(ZIEL_GDB) / "wohngebaeude_15min")

# Ziel-Dateien
DISTRICTS_OUT = str(ERG_DIR / "15min_ergebnis.shp")
CSV_FILE      = str(ERG_DIR / "15min_ergebnis.csv")

# =========================
# Helpers
# =========================
def pick_bezirk_field(fc, preferred=("sbzname","stadtbznam","bezirk","stadtbezirk","name","gen","sbznr","bezirk_id")):
    fields = arcpy.ListFields(fc)
    names = {f.name.lower(): f for f in fields}
    for w in preferred:
        f = names.get(w.lower())
        if f and f.type in ("String","Text"):
            return f.name
    for f in fields:
        if f.type in ("String","Text"):
            return f.name
    return arcpy.Describe(fc).OIDFieldName

def find_count_field(tbl):
    names = [f.name for f in arcpy.ListFields(tbl)]
    for n in names:
        if n.upper().startswith("COUNT_"):
            return n
    for n in names:
        if n.upper() == "FREQUENCY":
            return n
    raise RuntimeError("Kein COUNT-/FREQUENCY-Feld in Statistik-Tabelle gefunden.")

def add_if_missing(fc, name, ftype, **kw):
    if name not in [f.name for f in arcpy.ListFields(fc)]:
        arcpy.management.AddField(fc, name, ftype, **kw)

# =========================
# Checks
# =========================
for p in [DISTRICTS_SRC, WOHN_FC, str(ZIEL_GDB)]:
    if not arcpy.Exists(p):
        raise RuntimeError(f"Fehlt oder nicht vorhanden: {p}")

# =========================
# 1) Bezirke kopieren
# =========================
if arcpy.Exists(DISTRICTS_OUT):
    arcpy.management.Delete(DISTRICTS_OUT)
arcpy.management.CopyFeatures(DISTRICTS_SRC, DISTRICTS_OUT)

# =========================
# 2) Join-Keys bestimmen
# =========================
bez_field_districts = pick_bezirk_field(DISTRICTS_OUT)
if bez_field_districts in [f.name for f in arcpy.ListFields(WOHN_FC)]:
    bez_field_wohn = bez_field_districts
else:
    bez_field_wohn = pick_bezirk_field(WOHN_FC)

# =========================
# 3) Statistik über Gebäude
# =========================
OID_W = arcpy.Describe(WOHN_FC).OIDFieldName
tmp_stats = str(Path(ZIEL_GDB) / "tmp_stats_15min_counts")
if arcpy.Exists(tmp_stats):
    arcpy.management.Delete(tmp_stats)

for fld in ("zone_alle","zone_alle_bis1","zone_alle_bis2"):
    if fld not in [f.name for f in arcpy.ListFields(WOHN_FC)]:
        raise RuntimeError(f"Flag-Feld '{fld}' fehlt in {WOHN_FC}.")

arcpy.analysis.Statistics(
    in_table=WOHN_FC,
    out_table=tmp_stats,
    statistics_fields=[
        [OID_W, "COUNT"],
        ["zone_alle", "SUM"],
        ["zone_alle_bis1", "SUM"],
        ["zone_alle_bis2", "SUM"],
    ],
    case_field=[bez_field_wohn]
)

COUNT_F = find_count_field(tmp_stats)

# Dictionary: {bezirk: Werte}
stats = {}
with arcpy.da.SearchCursor(
    tmp_stats,
    [bez_field_wohn, COUNT_F, "SUM_zone_alle", "SUM_zone_alle_bis1", "SUM_zone_alle_bis2"]
) as cur:
    for b, total, s_all, s_b1, s_b2 in cur:
        key = str(b).strip() if b is not None else ""
        stats[key] = {
            "total": int(total or 0),
            "alle": int(s_all or 0),
            "b1": int(s_b1 or 0),
            "b2": int(s_b2 or 0),
        }

# =========================
# 4) Felder im Ergebnis-Shapefile anlegen (kurze Namen)
# =========================
F_WTOTAL = "wohn_total"
F_ZALLE  = "zone_alle"
F_ZB1    = "zone_b1"
F_ZB2    = "zone_b2"
F_PALLE  = "pro_alle"
F_PZ1    = "pro_zone1"   # NEU: statt pro_mind1
F_PZ2    = "pro_zone2"   # NEU: statt pro_mind2

add_if_missing(DISTRICTS_OUT, F_WTOTAL, "LONG")
add_if_missing(DISTRICTS_OUT, F_ZALLE,  "LONG")
add_if_missing(DISTRICTS_OUT, F_ZB1,    "LONG")
add_if_missing(DISTRICTS_OUT, F_ZB2,    "LONG")
add_if_missing(DISTRICTS_OUT, F_PALLE,  "DOUBLE")
add_if_missing(DISTRICTS_OUT, F_PZ1,    "DOUBLE")
add_if_missing(DISTRICTS_OUT, F_PZ2,    "DOUBLE")

# =========================
# 5) Werte & Quoten (in % mit 2 Nachkommastellen)
# =========================
with arcpy.da.UpdateCursor(
    DISTRICTS_OUT,
    [bez_field_districts, F_WTOTAL, F_ZALLE, F_ZB1, F_ZB2, F_PALLE, F_PZ1, F_PZ2]
) as ucur:
    for row in ucur:
        key = str(row[0]).strip() if row[0] is not None else ""
        rec = stats.get(key, {"total": 0, "alle": 0, "b1": 0, "b2": 0})
        total = rec["total"]
        alle, b1, b2 = rec["alle"], rec["b1"], rec["b2"]

        # NEUE Definitionen: jeder Zonentyp separat bezogen auf wohn_total
        pro_alle  = round((alle / total * 100) if total else 0.0, 2)
        pro_zone1 = round((b1   / total * 100) if total else 0.0, 2)
        pro_zone2 = round((b2   / total * 100) if total else 0.0, 2)

        row[1] = total
        row[2] = alle
        row[3] = b1
        row[4] = b2
        row[5] = pro_alle
        row[6] = pro_zone1
        row[7] = pro_zone2
        ucur.updateRow(row)

# =========================
# 6) CSV-Export
# =========================
with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
    writer = csv.writer(f, delimiter=";")

    # ---- Header schreiben ----
    writer.writerow([
        sbzname, sbznr,
        "wohn_total", "zone_alle", "zone_b1", "zone_b2",
        "pro_alle", "pro_zone1", "pro_zone2"
    ])

    # ---- Daten schreiben ----
    with arcpy.da.SearchCursor(
        DISTRICTS_OUT,
        [sbzname, sbznr, F_WTOTAL, F_ZALLE, F_ZB1, F_ZB2, F_PALLE, F_PZ1, F_PZ2]
    ) as cur:
        for row in cur:
            writer.writerow(row)

# =========================
# 7) Aufräumen & Abschluss
# =========================
try:
    arcpy.management.Delete(tmp_stats)
except Exception:
    pass

print(f"✅ Ergebnis gespeichert: {DISTRICTS_OUT}")
print(f"✅ CSV exportiert: {CSV_FILE}")
print("   Felder: wohn_total, zone_alle, zone_b1, zone_b2, pro_alle, pro_zone1, pro_zone2 (in %)")
print(f"   Join-Felder: Bezirke='{bez_field_districts}' ↔ Gebäude='{bez_field_wohn}'")

# -- coding: utf-8 --
"""
Interaktive 15-Minuten-Karte
- Nutzt OUT/15min_ergebnisse/15min_ergebnis.shp
- Zonen aus TMP/15min/ziel_15min.gdb (falls vorhanden)
- Reprojiziert alles nach WGS84, exportiert als GeoJSON, baut Folium-HTML
"""

import os
from pathlib import Path
import json
import arcpy

arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

# =========================
# Pfade (wie bei dir üblich)
# =========================
BASE_DIR = TMP / f"daten_{stadt}"
ZIEL_GDB = TMP / "15min" / "ziel_15min.gdb"

ERG_DIR = OUT / "15min_ergebnisse"
ERG_DIR.mkdir(parents=True, exist_ok=True)

RESULT_SHP = ERG_DIR / "15min_ergebnis.shp"          # dein Ergebnis (Shapefile)
HTML_OUT   = ERG_DIR / "15min_karte.html"

# Zonen (optional, wenn vorhanden)
SA_ALL = ZIEL_GDB / "sa_overlap_alle"
SA_B1  = ZIEL_GDB / "sa_overlap_alle_bis_1"
SA_B2  = ZIEL_GDB / "sa_overlap_alle_bis_2"

# GeoJSON-Ziele
GJ_DISTRICTS = ERG_DIR / "15min_ergebnis.geojson"
GJ_ZONES = {
    "alle_bis_2": (SA_B2, ERG_DIR / "sa_overlap_alle_bis_2.geojson"),
    "alle_bis_1": (SA_B1, ERG_DIR / "sa_overlap_alle_bis_1.geojson"),
    "alle":      (SA_ALL, ERG_DIR / "sa_overlap_alle.geojson"),
}

# =========================
# Helpers
# =========================
def ensure_tmp_gdb(base_dir: Path) -> str:
    gdb = base_dir / "tmp_wgs84.gdb"
    if not arcpy.Exists(str(gdb)):
        arcpy.management.CreateFileGDB(str(base_dir), gdb.name)
    return str(gdb)

TMP_GDB = ensure_tmp_gdb(ERG_DIR)

def to_wgs84(fc_in: str, out_name: str) -> str:
    """Projiziere fc_in nach WGS84 in TMP_GDB/out_name und gib Pfad zurück."""
    sr = arcpy.Describe(fc_in).spatialReference
    out_fc = str(Path(TMP_GDB) / out_name)
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)
    if sr and (sr.factoryCode == 4326 or sr.name == "GCS_WGS_1984"):
        arcpy.management.CopyFeatures(fc_in, out_fc)
    else:
        arcpy.management.Project(fc_in, out_fc, arcpy.SpatialReference(4326))
    return out_fc

def features_to_geojson(fc_in: str, gj_out: str):
    if os.path.exists(gj_out):
        os.remove(gj_out)
    arcpy.conversion.FeaturesToJSON(
        in_features=fc_in,
        out_json_file=gj_out,
        format_json="FORMATTED",
        include_z_values="NO_Z_VALUES",
        include_m_values="NO_M_VALUES",
        geoJSON="GEOJSON",
        outputToWGS84="WGS84",
    )

def get_center_from_extent(fc: str):
    ext = arcpy.Describe(fc).extent
    return (ext.YMin + ext.YMax) / 2.0, (ext.XMin + ext.XMax) / 2.0  # lat, lon

def pick_bezirk_field(fc, preferred=("sbzname","stadtbznam","bezirk","stadtbezirk","name","gen")):
    names = {f.name.lower(): f for f in arcpy.ListFields(fc)}
    for w in preferred:
        f = names.get(w.lower())
        if f and f.type in ("String","Text"):
            return f.name
    for f in arcpy.ListFields(fc):
        if f.type in ("String","Text"):
            return f.name
    return arcpy.Describe(fc).OIDFieldName

def fmt_pct(val):
    """Zahl -> '12,34' (String)"""
    try:
        v = float(val)
    except Exception:
        return "0,00"
    return f"{v:.2f}".replace(".", ",")

# Feldnamen aus deinem Ergebnis (Shapefile-Kurzformen)
F_WTOTAL = "wohn_total"
F_ZALLE  = "zone_alle"
F_ZB1    = "zone_b1"
F_ZB2    = "zone_b2"
F_PALLE  = "pro_alle"
F_PZ1    = "pro_zone1"
F_PZ2    = "pro_zone2"

# =========================
# Checks
# =========================
if not arcpy.Exists(str(RESULT_SHP)):
    raise RuntimeError(f"Ergebnis-Shapefile fehlt: {RESULT_SHP}")

# =========================
# 1) Reprojektion → WGS84
# =========================
RESULT_WGS = to_wgs84(str(RESULT_SHP), "result_districts_wgs84")

ZONES_WGS = {}
for key, (src_fc, _gj) in GJ_ZONES.items():
    if arcpy.Exists(str(src_fc)):
        ZONES_WGS[key] = to_wgs84(str(src_fc), f"{Path(str(src_fc)).name}_wgs84")

# =========================
# 2) Export als GeoJSON
# =========================
features_to_geojson(RESULT_WGS, str(GJ_DISTRICTS))
for key, (src_fc, gj_path) in GJ_ZONES.items():
    if key in ZONES_WGS:
        features_to_geojson(ZONES_WGS[key], str(gj_path))

# =========================
# 3) Folium-Karte aufbauen
# =========================
import folium

lat, lon = get_center_from_extent(RESULT_WGS)

# Basiskarte ohne LayerControl-Eintrag
m = folium.Map(location=[lat, lon], zoom_start=12, tiles=None, zoom_control=True)
folium.TileLayer("cartodbpositron", name=None, control=False).add_to(m)

# -------------------------
# Zonen
# -------------------------
CLR_B2   = "#FDE725"
CLR_B1   = "#7AD151"
CLR_A    = "#277F3E"
CLR_WOHN = "#000000"

def zone_style(color):
    return lambda _f: {"color": color, "weight": 1, "fillColor": color, "fillOpacity": 0.35}

LAYER_NAME_B2   = "Zone: bis zu 2 Kategorien fehlen"
LAYER_NAME_B1   = "Zone: bis zu 1 Kategorie fehlt"
LAYER_NAME_A    = "Zone: alle Kategorien erfüllt"
LAYER_NAME_WOHN = "Wohngebäude"

if arcpy.Exists(str(SA_B2)) and os.path.exists(str(GJ_ZONES["alle_bis_2"][1])):
    folium.GeoJson(str(GJ_ZONES["alle_bis_2"][1]), name=LAYER_NAME_B2,
                   style_function=zone_style(CLR_B2)).add_to(m)
if arcpy.Exists(str(SA_B1)) and os.path.exists(str(GJ_ZONES["alle_bis_1"][1])):
    folium.GeoJson(str(GJ_ZONES["alle_bis_1"][1]), name=LAYER_NAME_B1,
                   style_function=zone_style(CLR_B1)).add_to(m)
if arcpy.Exists(str(SA_ALL)) and os.path.exists(str(GJ_ZONES["alle"][1])):
    folium.GeoJson(str(GJ_ZONES["alle"][1]), name=LAYER_NAME_A,
                   style_function=zone_style(CLR_A)).add_to(m)

# === Wohngebäude-Layer: dissolve -> EIN Polygon, nur schwarzer Umriss ===
WOHN_FC  = ZIEL_GDB / "wohngebaeude_15min"
GJ_WOHN  = ERG_DIR / "wohngebaeude_15min.geojson"

if arcpy.Exists(str(WOHN_FC)):
    dissolved = str(Path(TMP_GDB) / "wohngebaeude_15min_diss")
    if arcpy.Exists(dissolved):
        arcpy.management.Delete(dissolved)
    arcpy.management.Dissolve(in_features=str(WOHN_FC),
                              out_feature_class=dissolved)
    WOHN_WGS = to_wgs84(dissolved, "wohngebaeude_15min_diss_wgs84")
    features_to_geojson(WOHN_WGS, str(GJ_WOHN))
    folium.GeoJson(
        str(GJ_WOHN),
        name=LAYER_NAME_WOHN,
        style_function=lambda _f: {
            "color": "#111111",     # schwarzer Umriss
            "weight": 0.6,
            "fillColor": "#000000",
            "fillOpacity": 0.08    # sehr leichte Füllung
        },
    ).add_to(m)
    print("✓ Wohngebäude-Layer (dissolved) hinzugefügt")
else:
    print("[INFO] Wohngebäude-Datei nicht gefunden, Layer wird übersprungen.")

# -------------------------
# Ergebnis-Layer: Stadtbezirke
# -------------------------
bez_field = pick_bezirk_field(RESULT_WGS)

# CSS für Tooltip
m.get_root().html.add_child(folium.Element("""
<style>
  .bezirk-tooltip {
    background-color:#ffffff !important;
    border:1px solid #111827 !important;
    color:#111827 !important;
    font-family:system-ui,"Segoe UI",Arial,sans-serif;
    font-size:12px;
    font-weight:600;
    padding:3px 7px;
    border-radius:4px;
    box-shadow:0 1px 3px rgba(0,0,0,0.35);
    opacity:1 !important;
  }
  .bezirk-tooltip.leaflet-tooltip-left:before,
  .bezirk-tooltip.leaflet-tooltip-right:before {
    border:none !important;
  }
</style>
"""))

fg_bezirke = folium.FeatureGroup(name="Stadtbezirke (Umriss)", show=True, control=False)

with open(GJ_DISTRICTS, "r", encoding="utf-8") as f:
    gj_distr = json.load(f)

for feat in gj_distr.get("features", []):
    props = feat.get("properties", {})
    bez = props.get(bez_field) or props.get("Name") or "Bezirk"

    p_all = fmt_pct(props.get(F_PALLE))
    p_z1  = fmt_pct(props.get(F_PZ1))
    p_z2  = fmt_pct(props.get(F_PZ2))

    popup_html = f"""
    <div style="font-family:system-ui,'Segoe UI',Arial;font-size:13px;line-height:1.4;min-width:320px;">
      <div style="font-weight:600;margin-bottom:4px;">{bez}</div>
      <div style="font-weight:600;margin-bottom:6px;">
        Anteil der Wohngebäude mit 15-Minuten-Erreichbarkeit
      </div>
      <table style="width:100%;border-collapse:collapse;margin-bottom:6px;">
        <tr>
          <td style="padding:2px 0;">Anteil Zone alle (%)</td>
          <td style="padding:2px 0;text-align:right;">{p_all} %</td>
        </tr>
        <tr>
          <td style="padding:2px 0;">Anteil Zone 1 (%)</td>
          <td style="padding:2px 0;text-align:right;">{p_z1} %</td>
        </tr>
        <tr>
          <td style="padding:2px 0;">Anteil Zone 2 (%)</td>
          <td style="padding:2px 0;text-align:right;">{p_z2} %</td>
        </tr>
      </table>
      <div style="font-size:11px;color:#4b5563;margin-top:4px;">
        <b>Info:</b> In <b>Zone alle</b> sind alle definierten Kategorien der 15-Minuten-Stadt
        innerhalb von 15 Minuten erreichbar. In <b>Zone 1</b> fehlt genau eine dieser Kategorien,
        in <b>Zone 2</b> bis zu zwei.
      </div>
    </div>
    """

    folium.GeoJson(
        feat,
        style_function=lambda _f, c="#111111": {
            "color": c,
            "weight": 2.8,
            "fillOpacity": 0.0
        },
        highlight_function=lambda _f: {
            "color": "#2563EB",
            "weight": 3.5,
            "fillOpacity": 0.0
        },
        tooltip=folium.Tooltip(
            f"Bezirk: {bez}",
            sticky=False,
            class_name="bezirk-tooltip"
        ),
        popup=folium.Popup(popup_html, max_width=420),
    ).add_to(fg_bezirke)

fg_bezirke.add_to(m)

# -------------------------
# Legende
# -------------------------
def add_legend(map_obj):
    legend_html = f"""
    <div style="position: fixed; bottom: 14px; left: 14px; z-index: 9999;
                background: rgba(255,255,255,0.92); padding: 8px 10px;
                border: 1px solid #ccc; border-radius: 6px;
                font-family: system-ui,Segoe UI,Arial; font-size: 12px;">
      <div style="font-weight:600; margin-bottom:4px;">Legende</div>

      <div style="display:flex;align-items:center;gap:8px;margin:2px 0;">
        <span style="display:inline-block;width:20px;height:0;border-top:2px solid #111;"></span>
        <span>Stadtbezirke (Umriss)</span>
      </div>

      <div style="display:flex;align-items:center;gap:8px;margin:2px 0;">
        <span style="display:inline-block;width:16px;height:12px;
                     background:rgba(0,0,0,0.05);border:1px solid #111;"></span>
        <span>Wohngebäude</span>
      </div>

      <div style="font-weight:600; margin-top:6px;">Zonen (15-Minuten-Erreichbarkeit)</div>
      <div style="display:flex;align-items:center;gap:8px;margin:2px 0;">
        <span style="display:inline-block;width:14px;height:14px;background:{CLR_A};border:1px solid #555"></span>
        <span>Zone alle</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin:2px 0;">
        <span style="display:inline-block;width:14px;height:14px;background:{CLR_B1};border:1px solid #555"></span>
        <span>Zone 1 (eine Kategorie fehlt)</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin:2px 0;">
        <span style="display:inline-block;width:14px;height:14px;background:{CLR_B2};border:1px solid #555"></span>
        <span>Zone 2 (bis zu zwei fehlen)</span>
      </div>
    </div>"""
    map_obj.get_root().html.add_child(folium.Element(legend_html))

add_legend(m)

# -------------------------
# Kartentitel
# -------------------------
TITLE_TEXT = f"15-Minuten-Stadt – {stadt}"

title_html = f"""
<div style="
    position: fixed; top: 12px; left: 50%; transform: translateX(-50%);
    z-index: 9999; background: rgba(192,230,245,0.95);
    padding: 8px 14px; border-radius: 8px; border: 1px solid #ddd;
    font-family: system-ui,Segoe UI,Arial; font-size: 28px; font-weight: 600;">
    {TITLE_TEXT}
</div>
"""
m.get_root().html.add_child(folium.Element(title_html))

# -------------------------
# Info-Panel mit POI-Kategorien (unten rechts)
# -------------------------
info_panel = """
<style>
  .info-panel {
      position: fixed;
      right: 14px;
      bottom: 14px;
      z-index: 9999;
  }
  .info-card {
      display:none;
      background: rgba(255,255,255,0.97);
      padding: 10px 12px;
      border: 1px solid #ccc;
      border-radius: 8px;
      max-width: 360px;
      /* NEU: Höhe begrenzen + Scrollen erlauben */
      max-height: 70vh;
      overflow-y: auto;

      font-family: system-ui,Segoe UI,Arial;
      font-size: 12px;
      box-shadow:0 2px 6px rgba(0,0,0,0.25);
  }
  .info-toggle {
      background:#fff;
      border:1px solid #ccc;
      border-radius:999px;
      padding:8px 12px;
      cursor:pointer;
      box-shadow:0 1px 3px rgba(0,0,0,0.15);
      font-size:12px;
      margin-bottom:4px;
  }
  .info-table { width:100%; border-collapse:collapse; margin-top:4px; }
  .info-table th, .info-table td {
      padding:2px 4px;
      border-bottom:1px solid #e5e7eb;
  }
  .info-table th { text-align:left; font-weight:600; }
  .info-section {
      font-weight:600;
      margin-top:6px;
      margin-bottom:2px;
  }
  /* NEU: Close-Button oben rechts im Card */
  .info-close {
      position:absolute;
      top:6px;
      right:8px;
      border:none;
      background:transparent;
      font-size:14px;
      cursor:pointer;
      color:#6b7280;
  }
</style>
<div class="info-panel">
  <button id="infoToggle" class="info-toggle">Info 15-Minuten-Kategorien</button>
  <div id="infoCard" class="info-card">
    <button id="infoClose" class="info-close" aria-label="Schließen">×</button>

    <div style="font-weight:600; margin-bottom:4px; margin-right:18px;">
      Berücksichtigte Kategorien der 15-Minuten-Erreichbarkeit
    </div>
    <div style="font-size:11px; color:#4b5563; margin-bottom:4px;">
      Übersicht der POI-Kategorien, die in der Analyse verwendet wurden,
      inklusive Verkehrsmittel und Cluster (1.x = Gesundheit, 2.x = Freizeit,
      3 = Versorgung, 4.x = Bildung).
    </div>

    <div class="info-section">Gesundheit</div>
    <table class="info-table">
      <tr><th>Typ</th><th>Modus</th><th>Kategorie</th></tr>
      <tr><td>pharmacy (2101)</td><td>Zu Fuß</td><td>1.1</td></tr>
      <tr><td>clinic (2111)</td><td>Zu Fuß</td><td>1.2</td></tr>
      <tr><td>doctors (2120)</td><td>Zu Fuß</td><td>1.2</td></tr>
      <tr><td>dentist (2121)</td><td>Zu Fuß</td><td>1.2</td></tr>
    </table>

    <div class="info-section">Freizeit</div>
    <table class="info-table">
      <tr><th>Typ</th><th>Modus</th><th>Kategorie</th></tr>
      <tr><td>theatre (2201)</td><td>Fahrrad</td><td>2.1</td></tr>
      <tr><td>nightclub (2202)</td><td>Fahrrad</td><td>2.1</td></tr>
      <tr><td>museum (2722)</td><td>Fahrrad</td><td>2.1</td></tr>
      <tr><td>cinema (2203)</td><td>Fahrrad</td><td>2.1</td></tr>
      <tr><td>playground (2205)</td><td>Zu Fuß</td><td>2.2</td></tr>
      <tr><td>pitch (2252)</td><td>Zu Fuß</td><td>2.3</td></tr>
      <tr><td>sports_centre (2251)</td><td>Zu Fuß</td><td>2.3</td></tr>
      <tr><td>swimming_pool (2253)</td><td>Fahrrad</td><td>2.4*</td></tr>
    </table>
    <div style="font-size:10px;color:#6b7280;margin-top:2px;">
      * Nur offizielle Schwimmbäder mit Namen in den OSM-Daten.
    </div>

    <div class="info-section">Versorgung</div>
    <table class="info-table">
      <tr><th>Typ</th><th>Modus</th><th>Kategorie</th></tr>
      <tr><td>supermarket (2501)</td><td>Zu Fuß</td><td>3</td></tr>
      <tr><td>mall (2504)</td><td>Zu Fuß</td><td>3</td></tr>
      <tr><td>convenience (2511)</td><td>Zu Fuß</td><td>3</td></tr>
    </table>

    <div class="info-section">Bildung</div>
    <table class="info-table">
      <tr><th>Typ</th><th>Modus</th><th>Kategorie</th></tr>
      <tr><td>school (2082)</td><td>Zu Fuß</td><td>4.1</td></tr>
      <tr><td>kindergarten (2083)</td><td>Zu Fuß</td><td>4.2</td></tr>
      <tr><td>university (2081)</td><td>Fahrrad</td><td>4.3</td></tr>
      <tr><td>college (2084)</td><td>Fahrrad</td><td>4.3</td></tr>
    </table>
  </div>
</div>
<script>
  (function() {
    var btn   = document.getElementById('infoToggle');
    var card  = document.getElementById('infoCard');
    var close = document.getElementById('infoClose');

    btn.addEventListener('click', function() {
      card.style.display = (card.style.display === 'none' || card.style.display === '') ? 'block' : 'none';
    });

    close.addEventListener('click', function() {
      card.style.display = 'none';
    });
  })();
</script>
"""

m.get_root().html.add_child(folium.Element(info_panel))

# LayerControl
folium.LayerControl(collapsed=False).add_to(m)

m.save(str(HTML_OUT))
print(f"✅ GeoJSONs: {GJ_DISTRICTS} (+ evtl. Zonen)")
print(f"✅ Interaktive Karte gespeichert: {HTML_OUT}")

# -*- coding: utf-8 -*-
"""
Interaktive Karte: 15-Minuten-Stadt Kategorien
- Liest alle SA_* Feature Classes aus ...\temp\15min\ziel_15min.gdb
- Reprojiziert -> WGS84 in lokale Scratch-GDB
- Exportiert GeoJSON
- Folium-Karte mit LayerControl (oben rechts)
- Kategorien + Wohngebaeude + Stadtbezirke in der Legende
"""

import os, uuid, tempfile, json
from pathlib import Path
import arcpy, folium

arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

# -------------------- Pfade (Projektstruktur) --------------------
BASE_DIR = Path(TMP) / f"daten_{stadt}"
ZIEL_GDB = Path(TMP) / "15min" / "ziel_15min.gdb"

OUT_DIR  = Path(BASE) / r"output/15min_ergebnisse"
OUT_DIR.mkdir(parents=True, exist_ok=True)
GJ_DIR   = OUT_DIR / "exports_sa_geojson"
GJ_DIR.mkdir(parents=True, exist_ok=True)
HTML_OUT = OUT_DIR / "15min_kategorien_karte.html"

if not arcpy.Exists(os.fspath(ZIEL_GDB)):
    raise RuntimeError(f"GDB nicht gefunden: {ZIEL_GDB}")
arcpy.env.workspace = os.fspath(ZIEL_GDB)

# -------------------- lokale Scratch-GDB --------------------
def ensure_local_tmp_gdb() -> str:
    sgdb = arcpy.env.scratchGDB
    if sgdb and arcpy.Exists(sgdb):
        return sgdb
    temp_dir = tempfile.gettempdir()
    gdb = os.path.join(temp_dir, "tmp_wgs84.gdb")
    if not arcpy.Exists(gdb):
        arcpy.management.CreateFileGDB(temp_dir, "tmp_wgs84.gdb")
    return gdb

TMP_GDB = ensure_local_tmp_gdb()

# -------------------- Helper --------------------
def to_wgs84(fc_in: str, out_name: str) -> str:
    out_fc = os.path.join(TMP_GDB, out_name)
    if arcpy.Exists(out_fc):
        try:
            arcpy.management.Delete(out_fc)
        except Exception:
            out_fc = os.path.join(TMP_GDB, f"{out_name}_{uuid.uuid4().hex[:6]}")
    sr = arcpy.Describe(fc_in).spatialReference
    if sr and (getattr(sr, "factoryCode", None) == 4326 or sr.name in ("GCS_WGS_1984", "WGS_1984")):
        arcpy.management.CopyFeatures(fc_in, out_fc)
    else:
        arcpy.management.Project(fc_in, out_fc, arcpy.SpatialReference(4326))
    return out_fc

def features_to_geojson(fc_in: str, gj_out: str):
    gj_out = str(gj_out)
    if os.path.exists(gj_out):
        os.remove(gj_out)
    arcpy.conversion.FeaturesToJSON(
        in_features=fc_in,
        out_json_file=gj_out,
        format_json="FORMATTED",
        include_z_values="NO_Z_VALUES",
        include_m_values="NO_M_VALUES",
        geoJSON="GEOJSON",
        outputToWGS84="WGS84",
    )

def extent_center_latlon(fc: str):
    e = arcpy.Describe(fc).extent
    return (e.YMin + e.YMax) / 2.0, (e.XMin + e.XMax) / 2.0

def pick_districts_file(base_dir: Path) -> str:
    for name in ("stadtbezirke_cut.shp", "stadtbezirke.shp"):
        p = base_dir / name
        if p.exists():
            return str(p)
    raise RuntimeError("Keine 'stadtbezirke*.shp' im daten_{stadt}-Ordner gefunden.")

def pick_bezirk_field(fc, preferred=("sbzname","stadtbznam","bezirk","stadtbezirk","name","gen")):
    fields = arcpy.ListFields(fc)
    names = {f.name.lower(): f for f in fields}
    for w in preferred:
        f = names.get(w.lower())
        if f and f.type in ("String","Text"):
            return f.name
    for f in fields:
        if f.type in ("String","Text"):
            return f.name
    return arcpy.Describe(fc).OIDFieldName

# Farben fuer Kategorien
CAT_COLORS = {
    "bildung":    "#2b8cbe",
    "freizeit":   "#fdae61",
    "gesundheit": "#d7191c",
    "versorgung": "#7b3294",
}
DEFAULT_COLOR   = "#277F3E"
CLR_WOHN        = "#111111"   # Wohngebaeude-Umriss (schwarz)
CLR_BEZIRK      = "#111111"   # Stadtbezirks-Umriss (schwarz)

def pick_color_from_name(fc_name: str) -> str:
    name = fc_name.lower()
    for k, c in CAT_COLORS.items():
        if f"sa_{k}_" in name:
            return c
    return DEFAULT_COLOR

# --------- Definitionen-Mapping & Layer-Beschriftung ----------
DEF_MAP = {
    "gesundheit": {
        "1.1": "Apotheke",
        "1.2": "Klinik, Aerzte, Zahnaerzte",
    },
    "freizeit": {
        "2.1": "Theater, Museum, Kino, Nightclub",
        "2.2": "Spielplatz",
        "2.3": "Sportplaetze, Sportzentren",
        "2.4": "Schwimmbaeder (nur offizielle Baeder mit Namen)",
        "2.5": "Restaurant, Cafe, Bar, Biergarten",
    },
    "versorgung": {
        "3": "Supermarkt, Mall, Convenience",
    },
    "bildung": {
        "4.1": "Schule",
        "4.2": "Kindergarten",
        "4.3": "Universitaet/Hochschule/College",
    },
}

def label_with_definition(fc_name: str) -> str:
    base = fc_name.replace("SA_", "").replace("sa_", "")
    parts = base.split("_")
    if len(parts) < 2:
        return fc_name  # Fallback

    cat = parts[0].lower()

    if cat.startswith("overlap"):
        return base.replace("_", " ").capitalize()

    code = None
    mode = None
    dist = None

    nums = [p for p in parts[1:] if p.isdigit()]
    if len(nums) >= 2:
        code = f"{nums[0]}.{nums[1]}"
    elif len(nums) == 1:
        code = nums[0]

    for p in parts:
        if p == "walk":
            mode = "zu Fuss"
        elif p == "bike":
            mode = "Fahrrad"
        elif p.endswith("m") and any(ch.isdigit() for ch in p):
            dist = p

    pretty_cat = cat.capitalize()
    definition = None
    if cat in DEF_MAP:
        if code and code in DEF_MAP[cat]:
            definition = DEF_MAP[cat][code]
        elif code is None and "3" in DEF_MAP.get(cat, {}):
            definition = DEF_MAP[cat]["3"]

    if definition:
        suffix = []
        if mode:
            suffix.append(mode)
        if dist:
            suffix.append(dist)
        suffix_txt = (" — " + " ".join(suffix)) if suffix else ""
        return f"{pretty_cat} {code}: {definition}{suffix_txt}" if code else f"{pretty_cat}: {definition}{suffix_txt}"
    else:
        rest = " ".join(parts[1:]).replace("walk", "zu Fuss").replace("bike", "Fahrrad")
        return f"{pretty_cat} – {rest}"

# -------------------- SA_* einsammeln (ohne Overlap) --------------------
all_sa = arcpy.ListFeatureClasses("SA_*") or []
sa_layers = [fc for fc in all_sa if not fc.lower().startswith("sa_overlap")]

if not sa_layers:
    raise RuntimeError("Keine passenden SA_*-Layer in der GDB gefunden (Overlap-Layer werden ignoriert).")

# -------------------- reprojizieren + export --------------------
gj_paths, first_fc = [], None
for fc in sa_layers:
    in_fc  = os.path.join(os.fspath(ZIEL_GDB), fc)
    out_fc = to_wgs84(in_fc, f"{fc}_wgs84")
    gj_out = GJ_DIR / f"{fc}.geojson"
    features_to_geojson(out_fc, gj_out)

    label = label_with_definition(fc)
    color = pick_color_from_name(fc)
    gj_paths.append((label, str(gj_out), color))

    if first_fc is None:
        first_fc = out_fc

# -------------------- Wohngebaeude (dissolved) vorbereiten --------------------
# Basis-Featureclass für Wohngebäude wählen
base_wohn = None

# 1) bevorzugt: 'wohngebaeude_15min'
cand_fc = os.path.join(os.fspath(ZIEL_GDB), "wohngebaeude_15min")
if arcpy.Exists(cand_fc):
    base_wohn = cand_fc
else:
    # 2) sonst: erstes Featureclass mit "wohn" im Namen
    for cand in (arcpy.ListFeatureClasses("*wohn*") or []):
        base_wohn = os.path.join(os.fspath(ZIEL_GDB), cand)
        break

GJ_WOHN = None
if base_wohn and arcpy.Exists(base_wohn):
    # Zielpfad für dissolved-Version
    wohn_diss = os.path.join(os.fspath(ZIEL_GDB), "wohngebaeude_15min_diss")

    # Wenn Basis bereits der Dissolve-Name ist, nicht nochmal dissolven
    if os.path.normpath(base_wohn).lower() == os.path.normpath(wohn_diss).lower():
        final_fc = base_wohn
    else:
        if arcpy.Exists(wohn_diss):
            arcpy.management.Delete(wohn_diss)

        arcpy.management.Dissolve(
            in_features=base_wohn,
            out_feature_class=wohn_diss,
            dissolve_field="",          # alles zu einem Multipart-Feature
            multi_part="MULTI_PART"
        )
        final_fc = wohn_diss

    # Danach in WGS84 projizieren und als GeoJSON exportieren
    WOHN_WGS = to_wgs84(final_fc, "wohngebaeude_15min_diss_wgs84")
    GJ_WOHN = GJ_DIR / "wohngebaeude_15min_diss.geojson"
    features_to_geojson(WOHN_WGS, GJ_WOHN)
    print("Wohngebaeude-Layer (dissolved) vorbereitet:", GJ_WOHN)
else:
    print("[INFO] Kein Wohngebaeude-Layer gefunden, dieser Teil wird uebersprungen.")

# -------------------- Stadtbezirke vorbereiten --------------------
try:
    DISTRICTS_SRC = pick_districts_file(BASE_DIR)
    BEZ_WGS = to_wgs84(DISTRICTS_SRC, "stadtbezirke_wgs84")
    GJ_BEZ  = GJ_DIR / "stadtbezirke.geojson"
    features_to_geojson(BEZ_WGS, GJ_BEZ)
    BEZ_NAME_FIELD = pick_bezirk_field(BEZ_WGS)

    transl = str.maketrans({
        "ä": "ae", "ö": "oe", "ü": "ue",
        "Ä": "Ae", "Ö": "Oe", "Ü": "Ue",
        "ß": "ss",
    })
    with open(GJ_BEZ, "r", encoding="utf-8") as f:
        gj_data = json.load(f)
    for feat in gj_data.get("features", []):
        props = feat.get("properties", {})
        raw_name = str(props.get(BEZ_NAME_FIELD, ""))
        props["bez_label"] = raw_name.translate(transl)
    with open(GJ_BEZ, "w", encoding="utf-8") as f:
        json.dump(gj_data, f, ensure_ascii=False)

    print("Stadtbezirke-Layer vorbereitet:", GJ_BEZ, "| Namensfeld:", BEZ_NAME_FIELD)
except Exception as e:
    GJ_BEZ = None
    print("[INFO] Stadtbezirke konnten nicht geladen werden:", e)

# -------------------- Karte bauen --------------------
lat, lon = extent_center_latlon(first_fc)

m = folium.Map(location=[lat, lon], zoom_start=12, tiles=None, zoom_control=True)
folium.TileLayer("cartodbpositron", name=None, control=False).add_to(m)

try:
    folium.map.CustomPane("districts_top", z_index=750).add_to(m)
except Exception:
    pass

TITLE_TEXT = f"15-Minuten-Stadt <br>Kategorien — {stadt}"
title_html = f"""
<div style="
    position: fixed; top: 12px; left: 50%; transform: translateX(-50%);
    z-index: 900; background: rgba(192,230,245,0.95);
    padding: 8px 14px; border-radius: 8px; border: 1px solid #ddd;
    font-family: system-ui,Segoe UI,Arial; font-size: 28px; font-weight: 600;">
    {TITLE_TEXT}
</div>
"""
m.get_root().html.add_child(folium.Element(title_html))

# Stadtbezirke
if GJ_BEZ and os.path.exists(str(GJ_BEZ)):
    fg_bez = folium.FeatureGroup(name="Stadtbezirke (Umriss)", show=True, control=False)
    folium.GeoJson(
        str(GJ_BEZ),
        pane="districts_top",
        style_function=lambda _f: {
            "color": CLR_BEZIRK,
            "weight": 2.0,
            "fill": True,
            "fillOpacity": 0.0,
            "opacity": 1.0,
        },
        tooltip=folium.features.GeoJsonTooltip(
            fields=["bez_label"],
            aliases=["Bezirk"],
            sticky=False
        )
    ).add_to(fg_bez)
    fg_bez.add_to(m)

# Wohngebaeude
if GJ_WOHN and os.path.exists(str(GJ_WOHN)):
    fg_wohn = folium.FeatureGroup(name="Wohngebaeude", show=True, control=True)
    folium.GeoJson(
        str(GJ_WOHN),
        style_function=lambda _f: {
            "color": CLR_WOHN,
            "weight": 0.7,
            "fillColor": "#f3f4f6",
            "fillOpacity": 0.25,
        }
    ).add_to(fg_wohn)
    fg_wohn.add_to(m)

# Legende
legend_html = f"""
<div style="position: fixed; bottom: 14px; left: 14px; z-index: 900;
            background: rgba(255,255,255,0.92); padding: 8px 10px;
            border: 1px solid #ccc; border-radius: 6px;
            font-family: system-ui,Segoe UI,Arial; font-size: 12px;">
  <div style="font-weight:600; margin-bottom:4px;">Kategorien</div>
  {''.join([
    f'<div style="display:flex;align-items:center;gap:8px;margin:2px 0;">'
    f'<span style="display:inline-block;width:14px;height:14px;background:{col};border:1px solid #555"></span>'
    f'<span>{cat.capitalize()}</span></div>'
    for cat, col in CAT_COLORS.items()
  ])}
  <div style="font-weight:600; margin-top:6px;">Weitere Layer</div>
  <div style="display:flex;align-items:center;gap:8px;margin:2px 0;">
    <span style="display:inline-block;width:18px;height:10px;
                 background:#f3f4f6;border:1px solid {CLR_WOHN};"></span>
    <span>Wohngebaeude</span>
  </div>
  <div style="display:flex;align-items:center;gap:8px;margin:2px 0;">
    <span style="display:inline-block;width:20px;height:0;border-top:2px solid {CLR_BEZIRK};"></span>
    <span>Stadtbezirke (Umriss)</span>
  </div>
</div>
"""
m.get_root().html.add_child(folium.Element(legend_html))

def make_style(color):
    return lambda _f: {
        "color": color,
        "weight": 1,
        "fillColor": color,
        "fillOpacity": 0.35,
    }

for label, gj, color in sorted(gj_paths, key=lambda x: x[0].lower()):
    grp = folium.FeatureGroup(name=label, show=False)
    folium.GeoJson(gj, name=label, style_function=make_style(color)).add_to(grp)
    grp.add_to(m)

folium.LayerControl(collapsed=False, position="topright").add_to(m)

m.save(str(HTML_OUT))
print("SA-Layer exportiert nach:", GJ_DIR)
print("Interaktive Karte gespeichert:", HTML_OUT)


# -*- coding: utf-8 -*-
"""
ÖPNV-Zugang – Schritt 1: Haltestellen aus OSM-Transportpunkten extrahieren
- sucht passende Punkt-FC (mit Feld 'code') in TMP/daten_{stadt}
- filtert auf Codes 5601, 5602, 5603, 5621, 5622
- speichert alles in TMP/oepnv/
"""

import os, csv
from pathlib import Path
import arcpy

arcpy.env.overwriteOutput = True

# ------------------------------------------------------------
# Pfade (deine Struktur)
# ------------------------------------------------------------
SRC_DIR   = TMP / f"daten_{stadt}"           # Quelle: OSM-Shapefiles/GDBs
OEV_DIR   = TMP / "oepnv"                    # Zielordner NUR in temp

OEV_GDB   = OEV_DIR / "oepnv.gdb"
CSV_SUMMARY = OEV_DIR / "haltestellen_by_code.csv"

OUT_FC_NAME = "oepnv_haltestellen"
TARGET_EPSG = 25832
STOP_CODES  = [5601, 5602, 5603, 5621, 5622]

# ------------------------------------------------------------
# Helfer
# ------------------------------------------------------------
def ensure_env():
    """legt temp/oepnv und Geodatabase an"""
    OEV_DIR.mkdir(parents=True, exist_ok=True)
    if not arcpy.Exists(str(OEV_GDB)):
        arcpy.management.CreateFileGDB(str(OEV_DIR), OEV_GDB.stem)

def build_in_clause(fc, field, values):
    fld = next((f for f in arcpy.ListFields(fc) if f.name.lower() == field.lower()), None)
    if fld is None:
        raise RuntimeError(f"Feld '{field}' nicht in {fc}.")
    delim = arcpy.AddFieldDelimiters(fc, fld.name)
    if fld.type in ("String", "Text"):
        vals = ",".join(f"'{str(v)}'" for v in values)
    else:
        vals = ",".join(str(int(v)) for v in values)
    return f"{delim} IN ({vals})"

def find_best_transport_points(search_root: Path):
    """Suche Punkt-FC mit Feld 'code' und den meisten Treffern auf STOP_CODES."""
    if not search_root.exists():
        raise RuntimeError(f"Quell-Ordner nicht gefunden: {search_root}")

    best_fc, best_cnt = None, -1
    for dirpath, dirnames, fcs in arcpy.da.Walk(str(search_root), datatype="FeatureClass"):
        for fc in fcs:
            fc_path = os.path.join(dirpath, fc)
            try:
                desc = arcpy.Describe(fc_path)
                if getattr(desc, "shapeType", "").upper() != "POINT":
                    continue
                fields_lower = {f.name.lower() for f in arcpy.ListFields(fc_path)}
                if "code" not in fields_lower:
                    continue
                name_hint = ("transport" in fc.lower())
                where = build_in_clause(fc_path, "code", STOP_CODES)
                lyr = arcpy.management.MakeFeatureLayer(fc_path, "lyr_test", where).getOutput(0)
                cnt = int(arcpy.management.GetCount(lyr)[0])
                arcpy.management.Delete(lyr)
                if cnt > 0 and (cnt > best_cnt or (cnt == best_cnt and name_hint)):
                    best_fc, best_cnt = fc_path, cnt
            except Exception:
                pass
    if not best_fc:
        raise RuntimeError(f"Keine passende Punkt-FC mit Treffern auf {STOP_CODES} unter {search_root} gefunden.")
    return best_fc, best_cnt

# ------------------------------------------------------------
# Ausführung
# ------------------------------------------------------------
ensure_env()

src_fc, preview = find_best_transport_points(Path(SRC_DIR))
print(f"[INFO] Quelle: {src_fc}  (erste Treffer auf Codes: {preview})")

# Hinweis KBS
sr = arcpy.Describe(src_fc).spatialReference
if sr and getattr(sr, "factoryCode", None) != TARGET_EPSG:
    print(f"[HINWEIS] Quell-KBS ist {sr.name} (EPSG {sr.factoryCode}); Ziel ist EPSG {TARGET_EPSG}.")

# Auswahl & Ausgabe
where = build_in_clause(src_fc, "code", STOP_CODES)
out_fc = str(OEV_GDB / OUT_FC_NAME)
if arcpy.Exists(out_fc):
    arcpy.management.Delete(out_fc)

sel_layer = arcpy.management.MakeFeatureLayer(src_fc, "haltestellen_sel", where).getOutput(0)
arcpy.management.CopyFeatures(sel_layer, out_fc)
arcpy.management.Delete(sel_layer)

total = int(arcpy.management.GetCount(out_fc)[0])
print(f"✅ {OUT_FC_NAME} erstellt: {out_fc}  (Anzahl: {total})")

# CSV-Statistik je Code
code_counts = {}
for c in STOP_CODES:
    where_c = build_in_clause(out_fc, "code", [c])
    lyr_c = arcpy.management.MakeFeatureLayer(out_fc, f"code_{c}", where_c).getOutput(0)
    code_counts[c] = int(arcpy.management.GetCount(lyr_c)[0])
    arcpy.management.Delete(lyr_c)

with open(str(CSV_SUMMARY), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f, delimiter=";")
    w.writerow(["code", "anzahl"])
    for c in STOP_CODES:
        w.writerow([c, code_counts.get(c, 0)])

print(f"📝 CSV-Übersicht geschrieben: {CSV_SUMMARY}")
print("Fertig.")


# -*- coding: utf-8 -*-
import os
from pathlib import Path
import arcpy

arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

# =========================
# 1) Pfade (deine Struktur)
# =========================
SRC_DIR     = TMP / f"daten_{stadt}"                  # z.B. ...\temp\daten_Hannover
WEGENETZ_GDB = SRC_DIR / "wegenetz.gdb"               # enthält wegenetz_fd / ND
FD_NAME     = "wegenetz_fd"                           # Feature Dataset-Name (laut Screenshot)
ND_NAME     = "wegenetz_ND"                           # ND-Name (laut Screenshot)

# (LESEN)
FD_ZIEL  = str(WEGENETZ_GDB / FD_NAME)
ND_PATH  = str(WEGENETZ_GDB / FD_NAME / ND_NAME)      # <— wird unten robust geprüft

# (SCHREIBEN) Alles NUR in temp/oepnv
OEPNV_DIR = TMP / "oepnv"
OEPNV_DIR.mkdir(parents=True, exist_ok=True)
OEPNV_GDB = OEPNV_DIR / "oepnv.gdb"
if not arcpy.Exists(str(OEPNV_GDB)):
    arcpy.management.CreateFileGDB(str(OEPNV_DIR), OEPNV_GDB.stem)

# Haltestellen (müssen vorher erzeugt worden sein – ebenfalls in temp/oepnv)
HALTESTELLEN = str(OEPNV_GDB / "oepnv_haltestellen")

# Arbeitsumgebungen
arcpy.env.workspace = str(OEPNV_GDB)
arcpy.env.scratchWorkspace = str(OEPNV_GDB)

# Service-Area-Distanzen (Meter)
BREAKS = [150, 300, 500, 750, 1000]
SEARCH_TOL = "50 Meters"

# =========================
# 2) Hilfsfunktionen
# =========================
def find_nd_fallback():
    """Falls Name/Ort abweicht: suche ein beliebiges Network Dataset unter wegenetz.gdb."""
    if not arcpy.Exists(str(WEGENETZ_GDB)):
        raise RuntimeError(f"Wege-GDB nicht gefunden: {WEGENETZ_GDB}")
    for dirpath, dirnames, datasets in arcpy.da.Walk(str(WEGENETZ_GDB), datatype="NetworkDataset"):
        for nd in datasets:
            return os.path.join(dirpath, nd)
    raise RuntimeError("Kein Network Dataset in wegenetz.gdb gefunden.")

def ensure_inputs():
    # ND prüfen / ggf. automatisch finden
    nd = ND_PATH if arcpy.Exists(ND_PATH) else find_nd_fallback()
    if not arcpy.Exists(HALTESTELLEN):
        raise RuntimeError(f"Haltestellen fehlen: {HALTESTELLEN}")
    return nd

def pick_impedance(nd):
    """Bevorzugt 'Meters' oder 'Length'."""
    d = arcpy.Describe(nd)
    try:
        names = [a.name for a in d.attributes if getattr(a, "usageType", "").lower() == "cost"]
    except Exception:
        names = []
    if not names:
        names = ["Meters","Length","Kilometers","Time","Minutes"]
    for pref in ("Meters","Length"):
        if pref in names:
            return pref
    return names[0]

def pick_edge_source_name(nd):
    """Edge-Source-Name für search_criteria aus dem ND lesen."""
    d = arcpy.Describe(nd)
    try:
        for s in d.sources:
            if getattr(s, "sourceType", "").lower() == "edgesource":
                return s.name
    except Exception:
        pass
    # Fallbacks, falls das ND unüblich benannt ist:
    for guess in ("wegenetz_edges_clean","wegenetz_edges","edges"):
        if arcpy.Exists(os.path.join(os.path.dirname(nd), guess)):
            return guess
    raise RuntimeError("Keine Edge-Source im ND gefunden.")

def export_sa_polys(sa_layer, out_fc):
    """
    Kopiert den Polygon-Sublayer des übergebenen SA-Layers nach out_fc.
    Verwendet SelectData, damit es keine Verwechslung mit gleichnamigen
    Sub-Layern aus anderen SA-Layern gibt.
    """
    classes = arcpy.na.GetNAClassNames(sa_layer)
    # exakter Name je nach Sprache
    poly_name = classes.get("SAPolygons") or classes.get("SA Polygons")

    # Sub-Layer-Handle relativ zum aktuellen SA-Layer holen
    sub = arcpy.management.SelectData(sa_layer, poly_name).getOutput(0)

    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)

    # Toleranter als CopyFeatures für Sub-Layer:
    arcpy.conversion.FeatureClassToFeatureClass(
        in_features=sub,
        out_path=os.path.dirname(out_fc),
        out_name=os.path.basename(out_fc),
    )
    return out_fc

# =========================
# 3) Ausführen
# =========================
ND_PATH = ensure_inputs()
impedance = pick_impedance(ND_PATH)
edge_src  = pick_edge_source_name(ND_PATH)

print(f"[INFO] ND gelesen aus: {ND_PATH}")
print(f"[INFO] Impedanz: {impedance} | Edge-Source: {edge_src}")
print(f"[INFO] Ergebnisse werden NUR hier gespeichert: {OEPNV_GDB}")

arcpy.CheckOutExtension("network")
created = []

try:
    for brk in BREAKS:
        sa_name = f"SA_OEPNV_{brk}m"
        print(f"\n[INFO] Service Area {brk} m …")

        sa_layer = arcpy.na.MakeServiceAreaLayer(
            in_network_dataset=ND_PATH,
            out_network_analysis_layer=sa_name,
            impedance_attribute=impedance,
            travel_from_to="TRAVEL_FROM",
            default_break_values=str(brk),
            polygon_type="DETAILED_POLYS",
            merge="MERGE",
            nesting_type="RINGS",
            line_type="NO_LINES",
            overlap="OVERLAP",
            split="SPLIT",
            excluded_source_name="",
            accumulate_attribute_name="",
            UTurn_policy="ALLOW_UTURNS"
        ).getOutput(0)

        classes = arcpy.na.GetNAClassNames(sa_layer)
        fac_sub = classes["Facilities"]
        search_criteria = [[edge_src, "SHAPE"]]

        arcpy.na.AddLocations(
            in_network_analysis_layer=sa_layer,
            sub_layer=fac_sub,
            in_table=HALTESTELLEN,
            field_mappings="",
            search_tolerance=SEARCH_TOL,
            sort_field="",
            search_criteria=search_criteria,
            match_type="MATCH_TO_CLOSEST",
            append="CLEAR",
            snap_to_position_along_network="SNAP"
        )

        arcpy.na.Solve(sa_layer)
        print("   ✓ gelöst")

        out_raw  = str(OEPNV_GDB / f"oepnv_sa_{brk}_raw")
        out_zone = str(OEPNV_GDB / f"oepnv_zone_{brk}")
        export_sa_polys(sa_layer, out_raw)
        if arcpy.Exists(out_zone):
            arcpy.management.Delete(out_zone)
        arcpy.management.Dissolve(out_raw, out_zone)
        print(f"   ✓ exportiert: {out_zone}")
        created.append(out_zone)

finally:
    try:
        arcpy.CheckInExtension("network")
    except:
        pass

print("\nFERTIG. Zonen in temp/oepnv/oepnv.gdb:")
for p in created:
    print("  •", p)


# -*- coding: utf-8 -*-
import os
from pathlib import Path
import arcpy

arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

# === Pfade nach deiner Struktur ===
BASE_DIR    = TMP / f"daten_{stadt}"
IN_BLD_SHP  = str(BASE_DIR / "wohngebaeude_mit_bezirk.shp")

OEV_DIR     = TMP / "oepnv"
OEV_DIR.mkdir(parents=True, exist_ok=True)
OEV_GDB     = OEV_DIR / "oepnv.gdb"
if not arcpy.Exists(str(OEV_GDB)):
    arcpy.management.CreateFileGDB(str(OEV_DIR), OEV_GDB.stem)

DST_FC      = str(OEV_GDB / "wohngebaeude_oepnv")   # Zielkopie

# Zonen-Definition: Distanz -> (Feldname, Zonen-FC)
DIST_MAP = {
    150:  ("zone150",  str(OEV_GDB / "oepnv_zone_150")),
    300:  ("zone300",  str(OEV_GDB / "oepnv_zone_300")),
    500:  ("zone500",  str(OEV_GDB / "oepnv_zone_500")),
    750:  ("zone750",  str(OEV_GDB / "oepnv_zone_750")),
    1000: ("zone1000", str(OEV_GDB / "oepnv_zone_1000")),
}

# --- 1) Kopie der Gebäude erstellen ---
if arcpy.Exists(DST_FC):
    arcpy.management.Delete(DST_FC)
arcpy.management.CopyFeatures(IN_BLD_SHP, DST_FC)
print(f"✓ Kopiert: {IN_BLD_SHP}  →  {DST_FC}")

# --- 2) Felder anlegen & initial auf 0 setzen ---
existing = {f.name.lower() for f in arcpy.ListFields(DST_FC)}
for _, (fname, _) in DIST_MAP.items():
    if fname.lower() not in existing:
        arcpy.management.AddField(DST_FC, fname, "SHORT")
    arcpy.management.CalculateField(DST_FC, fname, "0", "PYTHON3")
print("✓ Zonen-Felder angelegt & auf 0 gesetzt")

# Layer der Gebäude
b_lyr = "_bld_oepnv_lyr"
if arcpy.Exists(b_lyr):
    arcpy.management.Delete(b_lyr)
arcpy.management.MakeFeatureLayer(DST_FC, b_lyr)

# --- 3) Je Distanz: Schwerpunkt-in-Zone → 1 setzen ---
for dist, (fname, zone_fc) in DIST_MAP.items():
    if not arcpy.Exists(zone_fc):
        raise RuntimeError(
            f"Zonen-Feature fehlt: {zone_fc}  (bitte vorher Service-Area für {dist} erzeugen)"
        )

    # Selektion: Gebäude, deren Mittelpunkt in die Zone fällt
    arcpy.management.SelectLayerByLocation(
        in_layer=b_lyr,
        overlap_type="HAVE_THEIR_CENTER_IN",
        select_features=zone_fc,
        selection_type="NEW_SELECTION"
    )

    sel_cnt = int(arcpy.management.GetCount(b_lyr)[0])
    if sel_cnt > 0:
        arcpy.management.CalculateField(b_lyr, fname, "1", "PYTHON3")
    arcpy.management.SelectLayerByAttribute(b_lyr, "CLEAR_SELECTION")

    print(f"✓ {fname}: {sel_cnt} Gebäude markiert (1)")

# Aufräumen
arcpy.management.Delete(b_lyr)

print("\nFertig. Ergebnis-Featureclass:")
print(" →", DST_FC)
print("   Felder:", ", ".join(n for n, _ in [DIST_MAP[d] for d in (150,300,500,750,1000)]))


# -*- coding: utf-8 -*-
import os, arcpy, csv
from pathlib import Path

arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

# -------------------------
# Pfade
# -------------------------
BASE_DIR = TMP / f"daten_{stadt}"

def pick_districts_file(base_dir: Path) -> str:
    """nimmt stadtbezirke.shp oder stadtbezirke_cut.shp aus daten_{stadt}"""
    for name in ("stadtbezirke.shp", "stadtbezirke_cut.shp"):
        p = base_dir / name
        if arcpy.Exists(str(p)):
            return str(p)
    raise RuntimeError(f"Keine 'stadtbezirke*.shp' unter {base_dir} gefunden.")

DISTRICTS_SRC = pick_districts_file(BASE_DIR)

# Gebäude-Ausgangsdaten
BLD_GDB = TMP / "oepnv" / "oepnv.gdb"
BLD_FC  = str(BLD_GDB / "wohngebaeude_oepnv")

# Ausgabeordner
OUT_DIR = OUT / "oepnv_ergebnisse"
OUT_DIR.mkdir(parents=True, exist_ok=True)

OUT_GDB = OUT_DIR / "oepnv.gdb"
if not arcpy.Exists(str(OUT_GDB)):
    arcpy.management.CreateFileGDB(str(OUT_DIR), OUT_GDB.stem)

DIST_OUT = str(OUT_GDB / "oepnv_ergebnis")

# Zonenfelder
ZONE_FIELDS = ["zone150", "zone300", "zone500", "zone750", "zone1000"]

# Prozentfelder
PRO_FIELDS = [f"pro_{''.join(ch for ch in z if ch.isdigit())}" for z in ZONE_FIELDS]

# -------------------------
# Helper
# -------------------------
def norm_key(val):
    """normiert Schlüsselwerte (Nummer/Name) als String"""
    return str(val).strip() if val is not None else ""

# -------------------------
# Checks & Kopie der Bezirke
# -------------------------
for p in (DISTRICTS_SRC, BLD_FC):
    if not arcpy.Exists(p):
        raise RuntimeError(f"Fehlt: {p}")

# Bezirke kopieren
if arcpy.Exists(DIST_OUT):
    arcpy.management.Delete(DIST_OUT)
arcpy.management.CopyFeatures(DISTRICTS_SRC, DIST_OUT)
print(f"✓ Bezirke kopiert → {DIST_OUT}")

# Prüfen, ob Felder existieren
dist_fields = [f.name for f in arcpy.ListFields(DIST_OUT)]
bld_fields  = [f.name for f in arcpy.ListFields(BLD_FC)]

if sbzname not in dist_fields:
    raise RuntimeError(f"Feld '{sbzname}' nicht im Bezirks-Shapefile {DIST_OUT}")
if sbznr not in dist_fields:
    raise RuntimeError(f"Feld '{sbznr}' nicht im Bezirks-Shapefile {DIST_OUT}")

if sbzname not in bld_fields:
    raise RuntimeError(f"Feld '{sbzname}' nicht in Gebäudedaten {BLD_FC}")
if sbznr not in bld_fields:
    raise RuntimeError(f"Feld '{sbznr}' nicht in Gebäudedaten {BLD_FC}")

# Zonenfelder prüfen
for zf in ZONE_FIELDS:
    if zf not in bld_fields:
        raise RuntimeError(f"Zonenfeld '{zf}' fehlt in {BLD_FC}")

# -------------------------
# 1) Aggregation über Gebäude
# -------------------------
agg = {}   # key: (nr, name)

read_fields = [sbznr, sbzname] + ZONE_FIELDS

with arcpy.da.SearchCursor(BLD_FC, read_fields) as cur:
    for row in cur:
        nr  = norm_key(row[0])
        nam = norm_key(row[1])
        key = (nr, nam)

        if key not in agg:
            agg[key] = {"wohn_total": 0, **{z: 0 for z in ZONE_FIELDS}}

        agg[key]["wohn_total"] += 1

        for idx, zf in enumerate(ZONE_FIELDS, start=2):
            try:
                agg[key][zf] += int(row[idx] or 0)
            except Exception:
                pass

print(f"✓ Aggregation erstellt für {len(agg)} Bezirks-Schlüssel")

# -------------------------
# 2) Felder im Ergebnis anlegen
# -------------------------
need_long_fields = ["wohn_total"] + ZONE_FIELDS
existing = {f.name.lower() for f in arcpy.ListFields(DIST_OUT)}

for f_name in need_long_fields:
    if f_name.lower() not in existing:
        arcpy.management.AddField(DIST_OUT, f_name, "LONG")

for pf in PRO_FIELDS:
    if pf.lower() not in existing:
        arcpy.management.AddField(DIST_OUT, pf, "DOUBLE", field_precision=10, field_scale=2)

print("✓ Attributefelder angelegt (wohn_total, Zonen, Pro-Felder)")

# -------------------------
# 3) Werte & Prozentwerte schreiben
# -------------------------
upd_fields = [sbznr, sbzname, "wohn_total"] + ZONE_FIELDS + PRO_FIELDS
n_zones = len(ZONE_FIELDS)

with arcpy.da.UpdateCursor(DIST_OUT, upd_fields) as ucur:
    for row in ucur:
        nr  = norm_key(row[0])
        nam = norm_key(row[1])
        key = (nr, nam)

        vals = agg.get(key)

        idx_wtotal = 2
        idx_zones_start = 3
        idx_pro_start   = 3 + n_zones

        if vals:
            wt = int(vals["wohn_total"])
            row[idx_wtotal] = wt

            for i, zf in enumerate(ZONE_FIELDS):
                row[idx_zones_start + i] = int(vals[zf])

            for i, zf in enumerate(ZONE_FIELDS):
                val = int(vals[zf])
                row[idx_pro_start + i] = round((val * 100.0 / wt), 2) if wt else 0.0

        else:
            row[idx_wtotal] = 0
            for i in range(n_zones):
                row[idx_zones_start + i] = 0
                row[idx_pro_start   + i] = 0.0

        ucur.updateRow(row)

print("✓ Felder befüllt: wohn_total, Zonen + Prozentwerte")

# -------------------------
# 4) CSV-Export
# -------------------------
csv_path = OUT_DIR / "oepnv_ergebnis.csv"

csv_fields = [sbznr, sbzname, "wohn_total"] + ZONE_FIELDS + PRO_FIELDS

with open(csv_path, "w", encoding="utf-8", newline="") as f:
    w = csv.writer(f, delimiter=",")
    w.writerow(csv_fields)
    with arcpy.da.SearchCursor(DIST_OUT, csv_fields) as cur:
        for row in cur:
            w.writerow(row)

print(f"💾 CSV exportiert: {csv_path}")
print(f"→ Ergebnis-Featureclass: {DIST_OUT}")


# ------------------------------------------------------------
# FOLIUM-KARTE FÜR ÖPNV-ERGEBNIS (WGS84 + GeoJSON + HTML)
# ------------------------------------------------------------
import os
from pathlib import Path
import arcpy
import folium
import json

arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

# ------------------------------------------------------------
# Grund-Parameter
# ------------------------------------------------------------
STADT = stadt   # kommt aus deinem Hauptskript

# ---- Pfade (OUT, TMP werden vorausgesetzt)
OUT_DIR   = OUT / "oepnv_ergebnisse"
OUT_DIR.mkdir(parents=True, exist_ok=True)
OUT_GDB   = OUT_DIR / "oepnv.gdb"
RESULT_FC = str(OUT_GDB / "oepnv_ergebnis")

# GDB mit ÖPNV-Zonen, Haltestellen usw.
BLD_GDB   = TMP / "oepnv" / "oepnv.gdb"

HTML_OUT  = str(OUT_DIR / "oepnv_karte.html")
GJ_ERG    = str(OUT_DIR / "oepnv_ergebnis.geojson")
GJ_BLDG   = str(OUT_DIR / "wohngebaeude_oepnv.geojson")
GJ_HALTE  = str(OUT_DIR / "oepnv_haltestellen.geojson")

# ------------------------------------------------------------
# temporäre WGS84-GDB
# ------------------------------------------------------------
def ensure_tmp_gdb(base_dir: Path) -> str:
    gdb = base_dir / "tmp_wgs84.gdb"
    if not arcpy.Exists(str(gdb)):
        arcpy.management.CreateFileGDB(str(base_dir), gdb.name)
    return str(gdb)

TMP_GDB = ensure_tmp_gdb(OUT_DIR)

# ------------------------------------------------------------
# Pfad zu den Wohngebäuden – variabel nach Stadt
# ------------------------------------------------------------
BLD_DIR = TMP / f"daten_{stadt}"
BLD_FC  = str(BLD_DIR / "wohngebaeude.shp")

# ------------------------------------------------------------
# Weitere Helfer
# ------------------------------------------------------------
def to_wgs84(fc_in: str, out_name: str) -> str:
    sr = arcpy.Describe(fc_in).spatialReference
    out_fc = str(Path(TMP_GDB) / out_name)
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)
    if sr and (sr.factoryCode == 4326 or sr.name == "GCS_WGS_1984"):
        arcpy.management.CopyFeatures(fc_in, out_fc)
    else:
        arcpy.management.Project(fc_in, out_fc, arcpy.SpatialReference(4326))
    return out_fc

def to_geojson(fc_in: str, gj_out: str):
    if os.path.exists(gj_out):
        os.remove(gj_out)
    arcpy.conversion.FeaturesToJSON(
        in_features=fc_in, out_json_file=gj_out,
        format_json="FORMATTED",
        include_z_values="NO_Z_VALUES",
        include_m_values="NO_M_VALUES",
        geoJSON="GEOJSON",
        outputToWGS84="WGS84",
    )

def get_center_from_extent(fc: str):
    ext = arcpy.Describe(fc).extent
    return (ext.YMin + ext.YMax) / 2.0, (ext.XMin + ext.XMax) / 2.0  # lat, lon

def pick_bezirk_field(fc):
    pref = ("sbzname","stadtbznam","bezirk","stadtbezirk","name","gen")
    names = {f.name.lower(): f for f in arcpy.ListFields(fc)}
    for w in pref:
        f = names.get(w.lower())
        if f and f.type in ("String","Text"):
            return f.name
    for f in arcpy.ListFields(fc):
        if f.type in ("String","Text"):
            return f.name
    return arcpy.Describe(fc).OIDFieldName

def strip_fields(fc: str, keep=None):
    """
    Entfernt alle Attribute außer OID, Systemfelder und optional 'keep'.
    Dadurch wird das GeoJSON klein.
    """
    if keep is None:
        keep = []

    desc = arcpy.Describe(fc)
    oid = desc.OIDFieldName

    PROTECTED = {
        oid.lower(),
        "shape", "geometry",
        "shape_length", "shape_area",
        "geom"
    }

    keep_lower = {k.lower() for k in keep}

    drop = []
    for f in arcpy.ListFields(fc):
        name = f.name.lower()

        if name in PROTECTED:
            continue
        if f.type in ("OID", "Geometry"):
            continue
        if name in keep_lower:
            continue

        drop.append(f.name)

    if drop:
        arcpy.management.DeleteField(fc, drop)


# -----------------------------
# Zonen-Featureclasses robust finden
# -----------------------------
def find_zone_fc(gdb: Path, meters: int):
    target = str(meters)
    for dirpath, dirnames, filenames in arcpy.da.Walk(str(gdb), datatype="FeatureClass"):
        for fc in filenames:
            name_l = fc.lower()
            if "zone" in name_l and target in name_l:
                return os.path.join(dirpath, fc)
    return None

ZONE_METERS = [150, 300, 500, 750, 1000]
ZONES_FC = {m: find_zone_fc(BLD_GDB, m) for m in ZONE_METERS}
ZONES_GJ = {m: str(OUT_DIR / f"zone_{m}.geojson") for m in ZONE_METERS}

# -----------------------------
# Service Areas (SA_OEPNV_...)
# -----------------------------
def find_sa_oepnv_fc(tmp_root: Path):
    want = {f"sa_oepnv_{m}m" for m in ZONE_METERS}
    want |= {f"saoepnv_{m}m" for m in ZONE_METERS}
    found = {}
    for dirpath, dirnames, filenames in arcpy.da.Walk(str(tmp_root), datatype="FeatureClass"):
        for fc in filenames:
            key = fc.lower()
            if key in want and key not in found:
                found[key] = os.path.join(dirpath, fc)
    sa = {}
    for m in ZONE_METERS:
        for variant in (f"sa_oepnv_{m}m", f"saoepnv_{m}m"):
            if variant in found:
                sa[m] = found[variant]
                break
    return sa

SA_FC = find_sa_oepnv_fc(TMP)
SA_GJ = {m: str(OUT_DIR / f"sa_oepnv_{m}m.geojson") for m in SA_FC.keys()}

# ------------------------------------------------------------
# Checks
# ------------------------------------------------------------
if not arcpy.Exists(RESULT_FC):
    raise RuntimeError(f"Ergebnis-Featureclass fehlt: {RESULT_FC}")

# ------------------------------------------------------------
# 1) reprojizieren -> WGS84  (inkl. Dissolve von Wohngebäuden und Haltestellen)
# ------------------------------------------------------------
ERG_WGS = to_wgs84(RESULT_FC, "oepnv_ergebnis_wgs84")

# Wohngebäude: projizieren + Dissolve zu einem Multipart-Polygon
BLD_WGS = None
if arcpy.Exists(BLD_FC):
    bld_proj = to_wgs84(BLD_FC, "wohngebaeude_oepnv_wgs84")
    BLD_WGS = str(Path(TMP_GDB) / "wohngebaeude_oepnv_diss_wgs84")
    if arcpy.Exists(BLD_WGS):
        arcpy.management.Delete(BLD_WGS)
    arcpy.management.Dissolve(
        in_features=bld_proj,
        out_feature_class=BLD_WGS,
        dissolve_field="",          # keine Felder -> ein Objekt
        multi_part="MULTI_PART"
    )
    strip_fields(BLD_WGS)

# Zonen
ZONES_WGS = {}
for m in ZONE_METERS:
    src = ZONES_FC[m]
    if src:
        ZONES_WGS[m] = to_wgs84(src, f"zone_{m}_wgs84")

# Service Areas
SA_WGS = {}
for m, src in SA_FC.items():
    SA_WGS[m] = to_wgs84(src, f"sa_oepnv_{m}m_wgs84")

# Haltestellen: projizieren + Dissolve zu einem MultiPoint
HALTE_WGS = None
HALTE_FC  = str(BLD_GDB / "oepnv_haltestellen")
if arcpy.Exists(HALTE_FC):
    halte_proj = to_wgs84(HALTE_FC, "oepnv_haltestellen_wgs84")
    HALTE_WGS  = str(Path(TMP_GDB) / "oepnv_haltestellen_wgs84_diss")
    if arcpy.Exists(HALTE_WGS):
        arcpy.management.Delete(HALTE_WGS)
    arcpy.management.Dissolve(
        in_features=halte_proj,
        out_feature_class=HALTE_WGS,
        dissolve_field="",          # alle Punkte zusammen
        multi_part="MULTI_PART"
    )
    strip_fields(HALTE_WGS)

# ------------------------------------------------------------
# 2) GeoJSON export
# ------------------------------------------------------------
to_geojson(ERG_WGS, GJ_ERG)
if BLD_WGS:
    to_geojson(BLD_WGS, GJ_BLDG)
for m in ZONES_WGS:
    to_geojson(ZONES_WGS[m], ZONES_GJ[m])
for m in SA_WGS:
    to_geojson(SA_WGS[m], SA_GJ[m])
if HALTE_WGS:
    to_geojson(HALTE_WGS, GJ_HALTE)
else:
    GJ_HALTE = None

# ============================================================
# 3) Folium-Karte
# ============================================================
lat, lon = get_center_from_extent(ERG_WGS)

map_ = folium.Map(
    location=[lat, lon],
    zoom_start=12,
    tiles=None,
    control_scale=True
)
folium.TileLayer(
    tiles="cartodbpositron",
    name="",
    control=False
).add_to(map_)

COLORS = {
    150:  "#006400",
    300:  "#2e7d32",
    500:  "#66bb6a",
    750:  "#ffd54f",
    1000: "#fb8c00",
}

HALTE_COLOR = "#d32f2f"

def style_zone(color, opacity=0.55):
    return {"color": color, "weight": 0.7, "fillColor": color, "fillOpacity": opacity}

def style_sa(color):
    return {"color": color, "weight": 2.0, "fillOpacity": 0.0, "dashArray": "6,4"}

# --- Zonen: richtige Reihenfolge für LayerControl (150 → 1000 m) ---
for dist in [150, 300, 500, 750, 1000]:
    gjp = ZONES_GJ.get(dist)
    if gjp and os.path.exists(gjp):
        op = {150:0.55, 300:0.52, 500:0.48, 750:0.40, 1000:0.35}[dist]
        folium.GeoJson(
            gjp,
            name=f"bis {dist} m",
            style_function=lambda _f, d=dist, o=op: style_zone(COLORS[d], opacity=o),
            smooth_factor=0.5,
            show=(dist == 150)
        ).add_to(map_)

# Service Areas
for dist in sorted(SA_GJ.keys()):
    gjp = SA_GJ[dist]
    if os.path.exists(gjp):
        folium.GeoJson(
            gjp,
            name=f"Service Area ÖPNV bis {dist} m",
            style_function=lambda _f, d=dist: style_sa(COLORS.get(d, "#999")),
            smooth_factor=0.5,
            show=False
        ).add_to(map_)

# Wohngebäude (Umriss, ein gemeinsamer Layer)
if BLD_WGS and os.path.exists(GJ_BLDG):
    folium.GeoJson(
        GJ_BLDG,
        name="Wohngebäude",
        style_function=lambda _f: {"color": "#000000", "weight": 0.4, "fillOpacity": 0.0},
        smooth_factor=0.3,
        show=True
    ).add_to(map_)

# Haltestellen (MultiPoint nach Dissolve)
if GJ_HALTE and os.path.exists(GJ_HALTE):
    halte_grp = folium.FeatureGroup(name="ÖPNV-Haltestellen", show=True)
    with open(GJ_HALTE, "r", encoding="utf-8") as f:
        data = json.load(f)

    for feat in data.get("features", []):
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")

        if gtype == "Point":
            coords_list = [geom.get("coordinates", [None, None])]
        elif gtype == "MultiPoint":
            coords_list = geom.get("coordinates", [])
        else:
            continue

        for coords in coords_list:
            if len(coords) < 2:
                continue
            lon_p, lat_p = coords[:2]
            if lat_p is None or lon_p is None:
                continue

            folium.CircleMarker(
                location=[lat_p, lon_p],
                radius=1,
                color=HALTE_COLOR,
                weight=1,
                fill=True,
                fill_color=HALTE_COLOR,
                fill_opacity=0.9,
                tooltip=None
            ).add_to(halte_grp)

    halte_grp.add_to(map_)

# ============================================================
# Stadtbezirke – Umriss + Popup
# ============================================================
CLR_BEZ = "#111111"

def style_bez(_f):
    return {"color": CLR_BEZ, "weight": 2.0, "opacity": 1.0, "fillOpacity": 0.0}

def highlight_bez(_f):
    return {"color": "#2563EB", "weight": 3.2, "opacity": 1.0, "fillOpacity": 0.0}

bez_field = pick_bezirk_field(ERG_WGS)
PRO_FIELDS  = ["pro_150","pro_300","pro_500","pro_750","pro_1000"]

with open(GJ_ERG, "r", encoding="utf-8") as f:
    gj_bez = json.load(f)

for feat in gj_bez["features"]:
    props = feat.get("properties", {})
    bez = props.get(bez_field, "Bezirk")

    label_map = {
        "pro_150":  "bis 150 m",
        "pro_300":  "bis 300 m",
        "pro_500":  "bis 500 m",
        "pro_750":  "bis 750 m",
        "pro_1000": "bis 1000 m",
    }

    rows = ""
    for f_name in PRO_FIELDS:
        label = label_map[f_name]
        raw_val = props.get(f_name)

        if raw_val is None or raw_val == "":
            val_str = "–"
        else:
            val_str = "{} %".format(raw_val)

        rows += (
            "<tr>"
            "<td style='padding:2px 6px;'>{0}</td>"
            "<td style='padding:2px 6px; text-align:right;'>{1}</td>"
            "</tr>".format(label, val_str)
        )

    popup_html = (
        "<div style='font-family:system-ui, Segoe UI, Arial; font-size:12px;'>"
        "<h4 style='margin:0 0 8px; font-size:14px;'>{0}</h4>"
        "<div style='font-weight:600;'>Anteil der Wohngebäude in Entfernung zur Haltestelle</div>"
        "<table style='width:100%; border-collapse:collapse; margin-top:4px;'>"
        "{1}"
        "</table>"
        "</div>"
    ).format(bez, rows)

    props["popup_html"] = popup_html
    feat["properties"] = props

fg_bezirke = folium.FeatureGroup(name="Stadtbezirke (Umriss)", show=True, control=False)

folium.GeoJson(
    gj_bez,
    style_function=style_bez,
    highlight_function=highlight_bez,
    tooltip=folium.GeoJsonTooltip(fields=[bez_field], aliases=["Bezirk"], sticky=False),
    popup=folium.GeoJsonPopup(
        fields=["popup_html"],
        aliases=[""],
        localize=False,
        labels=False,
        parse_html=True,
        max_width=520
    )
).add_to(fg_bezirke)

fg_bezirke.add_to(map_)

# ============================================================
# Titel und Legende
# ============================================================
title_html = (
    "<div style='"
    "position: fixed; top: 10px; left: 50%; transform: translateX(-50%);"
    "z-index: 9999; background: rgba(247,199,172,0.95); padding: 6px 12px;"
    "border-radius: 6px; border: 1px solid #ccc; font-family: system-ui, Segoe UI, Arial;"
    "font-size: 28px; font-weight: 600;'>"
    "ÖPNV-Zugänglichkeit – {0}"
    "</div>"
).format(STADT)
map_.get_root().html.add_child(folium.Element(title_html))

zone_rows = ""
for b in sorted(COLORS.keys()):
    zone_rows += (
        "<div style='display:flex;align-items:center;gap:8px;margin:2px 0;'>"
        "<span style='display:inline-block;width:14px;height:14px;"
        "background:{0};border:1px solid #555'></span>"
        "<span>bis {1} m</span>"
        "</div>"
    ).format(COLORS[b], b)

legend_html = (
    "<div style='position: fixed; bottom: 14px; left: 14px; z-index: 9999;"
    "background: rgba(255,255,255,0.95); padding: 8px 10px; border: 1px solid #ccc;"
    "border-radius: 6px; font-family: system-ui, Segoe UI, Arial; font-size: 12px;'>"
    "<div style='font-weight:600; margin-bottom:6px;'>Zonen (Entfernung zur Haltestelle)</div>"
    "{zones}"
    "<div style='margin-top:6px; font-weight:600;'>Weitere Layer</div>"
    "<div style='display:flex;align-items:center;gap:8px;margin:2px 0;'>"
    "<span style='display:inline-block;width:10px;height:10px;border-radius:50%;"
    "background:{halte};border:1px solid #555'></span>"
    "<span>ÖPNV-Haltestellen</span>"
    "</div>"
    "<div style='display:flex;align-items:center;gap:8px;margin:2px 0;'>"
    "<span style='display:inline-block;width:14px;height:8px;"
    "border:1px solid #000000;background:transparent;'></span>"
    "<span>Wohngebäude</span>"
    "</div>"
    "<div style='display:flex;align-items:center;gap:8px;margin:2px 0;'>"
    "<span style='display:inline-block;width:18px;height:0;border-top:2px solid #444;'></span>"
    "<span>Stadtbezirke (Umriss)</span>"
    "</div>"
    "</div>"
).format(zones=zone_rows, halte=HALTE_COLOR)

map_.get_root().html.add_child(folium.Element(legend_html))

folium.LayerControl(collapsed=False).add_to(map_)

map_.save(HTML_OUT)

print("Interaktive Karte gespeichert:", HTML_OUT)


min_area=10000

def gruenflaeche_schritt1(
    daten_dir,
    out_dir,
    codes=(7201, 7202, 7211),
    code_field="code",
    area_field="AREA_M2",
    min_area=10000,
    use_fixed_names=False,
    crs=None
):
    # Helper
    def _min_area_suffix(x):
        s = str(x).rstrip("0").rstrip(".").replace(".", "_")
        return f"ab{s}"
    def _pick_cut_landuse(base):
        for p in arcpy.da.Walk(str(base), datatype="FeatureClass", type="Polygon"):
            for fc in p[2]:
                name = fc.lower()
                if "landuse" in name and name.endswith("_cut.shp"):
                    return str(Path(p[0]) / fc)
        raise RuntimeError(f"Kein *_cut-Landuse-Shapefile in {daten_dir} gefunden.")

    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False
    if crs is None:
        crs = arcpy.env.outputCoordinateSystem

    landuse_fc = _pick_cut_landuse(daten_dir)

    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    gdb = out_dir / "gruenflaeche.gdb"
    if not arcpy.Exists(str(gdb)):
        arcpy.management.CreateFileGDB(str(out_dir), gdb.name)

    suffix = "abX" if use_fixed_names else _min_area_suffix(min_area)
    fc_raw   = str(gdb / "gruen_raw")
    fc_proj  = str(gdb / "gruen_raw_utm")
    fc_ab    = str(gdb / f"gruen_{suffix}")
    tbl_ab   = str(gdb / f"gruen_{suffix}_tbl")
    csv_ab   = str(out_dir / f"gruen_{suffix}.csv")

    # Codes filtern
    fld = next(f for f in arcpy.ListFields(landuse_fc) if f.name.lower() == code_field.lower())
    where_codes = f"{arcpy.AddFieldDelimiters(landuse_fc, fld.name)} IN ({','.join(str(int(v)) for v in codes)})"
    if arcpy.Exists(fc_raw): arcpy.management.Delete(fc_raw)
    arcpy.analysis.Select(landuse_fc, fc_raw, where_codes)

    # Projizieren/Kopieren
    src_sr = arcpy.Describe(fc_raw).spatialReference
    needs_project = (src_sr.factoryCode != getattr(crs, "factoryCode", -1)
                     and src_sr.linearUnitName.lower() not in ("meter", "metre"))
    if arcpy.Exists(fc_proj): arcpy.management.Delete(fc_proj)
    arcpy.management.Project(fc_raw, fc_proj, crs) if needs_project else arcpy.management.CopyFeatures(fc_raw, fc_proj)

    # Fläche berechnen
    if area_field not in [f.name for f in arcpy.ListFields(fc_proj)]:
        arcpy.management.AddField(fc_proj, area_field, "DOUBLE")
    arcpy.management.CalculateGeometryAttributes(fc_proj, [[area_field, "AREA"]], area_unit="SQUARE_METERS")

    # Mindestfläche selektieren
    if arcpy.Exists(fc_ab): arcpy.management.Delete(fc_ab)
    where_area = f"{arcpy.AddFieldDelimiters(fc_proj, area_field)} >= {min_area}"
    arcpy.analysis.Select(fc_proj, fc_ab, where_area)

    # Tabelle + CSV mit minimalen Feldern
    if arcpy.Exists(tbl_ab): arcpy.management.Delete(tbl_ab)
    keep = [area_field]
    if any(f.name.lower() == code_field.lower() for f in arcpy.ListFields(fc_ab)):
        keep.append(code_field)
    fm = arcpy.FieldMappings(); fm.addTable(fc_ab)
    for i in range(fm.fieldCount - 1, -1, -1):
        if fm.getFieldMap(i).outputField.name.lower() not in [k.lower() for k in keep]:
            fm.removeFieldMap(i)
    arcpy.conversion.TableToTable(fc_ab, str(gdb), Path(tbl_ab).name, field_mapping=fm)
    if os.path.exists(csv_ab): os.remove(csv_ab)
    arcpy.conversion.TableToTable(tbl_ab, str(out_dir), Path(csv_ab).name)

    return fc_ab, tbl_ab, csv_ab




DATEN_DIR = TMP / f"daten_{stadt}"
OUT_DIR   = TMP / "gruenflaeche"

fc, tbl, csv = gruenflaeche_schritt1(DATEN_DIR, OUT_DIR, min_area=10000)
print(fc, tbl, csv)

def gruenflaeche_schritt2(
    daten_dir,
    out_dir,
    suffix=None,
    min_area=min_area,
    use_fixed_names=False,
    area_field="AREA_M2",
    result_field="GRUENFLAECHE_M2",
    crs=None
):
    # Helpers
    def _min_area_suffix(x): return f"ab{str(x).rstrip('0').rstrip('.').replace('.', '_')}"
    def _pick_cut_bezirke(base):
        for p in Path(base).glob("stadtbezirke_cut.shp"): return str(p)
        for p in Path(base).rglob("*bezirke*_cut.shp"):   return str(p)
        for p in Path(base).rglob("*bezirk*_cut.shp"):    return str(p)
        raise RuntimeError(f"Kein *_cut-Bezirks-Shapefile in {base} gefunden.")

    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False
    if crs is None:
        crs = arcpy.env.outputCoordinateSystem or arcpy.SpatialReference(25832)

    suffix = suffix or ("abX" if use_fixed_names else _min_area_suffix(min_area))
    gdb = Path(out_dir) / "gruenflaeche.gdb"
    if not arcpy.Exists(str(gdb)):
        raise RuntimeError(f"GDB aus Schritt 1 fehlt: {gdb}")

    gruen_fc    = str(gdb / f"gruen_{suffix}")
    if not arcpy.Exists(gruen_fc):
        raise RuntimeError(f"Featureclass aus Schritt 1 nicht gefunden: {gruen_fc}")

    bezirke_src = _pick_cut_bezirke(Path(daten_dir))
    bezirke_utm = str(gdb / "stadtbezirke_gruenfl")
    intersect_fc = str(gdb / f"gruen_{suffix}_x_bezirke")
    stats_tbl    = str(gdb / f"gruen_{suffix}_sum_by_bez")
    csv_out      = str(Path(out_dir) / f"gruen_{suffix}_by_bezirk.csv")
    area_int     = "AREA_INT_M2"

    # Bezirke nach 25832 bringen
    if arcpy.Exists(bezirke_utm): arcpy.management.Delete(bezirke_utm)
    src_sr = arcpy.Describe(bezirke_src).spatialReference
    need_proj = (src_sr.factoryCode != getattr(crs, "factoryCode", -1)
                 and (src_sr.linearUnitName or "").lower() not in ("meter", "metre"))
    arcpy.management.Project(bezirke_src, bezirke_utm, crs) if need_proj else arcpy.management.CopyFeatures(bezirke_src, bezirke_utm)

    # Ergebnisfeld
    if result_field not in [f.name for f in arcpy.ListFields(bezirke_utm)]:
        arcpy.management.AddField(bezirke_utm, result_field, "DOUBLE")

    # Namensfeld bestimmen
    candidates = sbznr
    name_field = next((f.name for f in arcpy.ListFields(bezirke_utm) if f.name in candidates), None)
    if name_field is None:
        txt = [f.name for f in arcpy.ListFields(bezirke_utm) if f.type == "String"]
        name_field = txt[0] if txt else "OID@"

    # Intersect + Flächen neu berechnen
    for fc in (intersect_fc, stats_tbl):
        if arcpy.Exists(fc): arcpy.management.Delete(fc)

    arcpy.analysis.Intersect([gruen_fc, bezirke_utm], intersect_fc, "ALL", output_type="INPUT")
    if area_int not in [f.name for f in arcpy.ListFields(intersect_fc)]:
        arcpy.management.AddField(intersect_fc, area_int, "DOUBLE")
    arcpy.management.CalculateGeometryAttributes(intersect_fc, [[area_int, "AREA"]], area_unit="SQUARE_METERS")

    # Namensfeld im Intersect finden (robust gegen Präfixe)
    if name_field not in [f.name for f in arcpy.ListFields(intersect_fc)]:
        lower = name_field.lower()
        cand = [fn.name for fn in arcpy.ListFields(intersect_fc) if fn.name.lower().endswith(lower)]
        name_intersect = cand[0] if cand else "OBJECTID"
    else:
        name_intersect = name_field

    # Summen je Bezirk
    arcpy.analysis.Statistics(intersect_fc, stats_tbl, [[area_int, "SUM"]], case_field=name_intersect)
    sums = {}
    with arcpy.da.SearchCursor(stats_tbl, [name_intersect, f"SUM_{area_int}"]) as cur:
        for bez, s in cur: sums[str(bez)] = float(s or 0.0)

    # In Bezirke zurückschreiben + CSV exportieren
    rows = []
    with arcpy.da.UpdateCursor(bezirke_utm, [name_field, result_field]) as ucur:
        for bez, _ in ucur:
            val = sums.get(str(bez), 0.0)
            ucur.updateRow([bez, val])
            rows.append((str(bez), val))

    with open(csv_out, "w", encoding="utf-8") as f:
        f.write("Bezirk;Gruenflaeche_m2\n")
        for n, v in rows: f.write(f"{n};{v:.2f}\n")

    return bezirke_utm, csv_out


bez_fc, bez_csv = gruenflaeche_schritt2(
    daten_dir=TMP / f"daten_{stadt}",
    out_dir=TMP / "gruenflaeche",
    min_area=min_area
)
print(bez_fc, bez_csv)


def gruenflaeche_schritt3(
    out_dir_or_gdb,
    field_area="GRUENFLAECHE_M2",
    ew_candidates=("EW","EINWOHNER","EINWOHNER_Z","EINWOHNER_ANZ","EWZ","POP","POP_TOT","POP_TOTAL","BEV","BEV_GES","BEV_GESAMT"),
    new_field="GRUENQM_PRO_EW",
    new_field_1000="GRUENQM_PRO_1000EW"
):
    # Hilfen
    def _pick_bezirke_fc(gdb_path):
        ws_old = arcpy.env.workspace
        try:
            arcpy.env.workspace = gdb_path
            fcs = arcpy.ListFeatureClasses() or []
            for fc in fcs:
                if fc.lower() == "stadtbezirke_gruenfl":
                    return os.path.join(gdb_path, fc)
            cands = [fc for fc in fcs if "stadtbezirke" in fc.lower() and ("gruenfl" in fc.lower() or "gruen" in fc.lower())]
            if cands:
                return os.path.join(gdb_path, cands[0])
            raise RuntimeError("Keine passende FC (stadtbezirke_gruenfl) in der GDB gefunden.")
        finally:
            arcpy.env.workspace = ws_old

    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    gdb = Path(out_dir_or_gdb)
    gdb = gdb if gdb.suffix.lower()==".gdb" else (gdb / "gruenflaeche.gdb")
    if not arcpy.Exists(str(gdb)):
        raise RuntimeError(f"GDB nicht gefunden: {gdb}")

    bez_fc = _pick_bezirke_fc(str(gdb))

    # Pflichtfeld prüfen
    if field_area not in [f.name for f in arcpy.ListFields(bez_fc)]:
        raise RuntimeError(f"Flächenfeld '{field_area}' fehlt in {bez_fc}")

    # Einwohnerfeld bestimmen
    cand_upper = {c.upper() for c in ew_candidates}
    ew_field = next((f.name for f in arcpy.ListFields(bez_fc) if f.name.upper() in cand_upper), None)
    if ew_field is None:
        raise RuntimeError("Kein Einwohner-Feld gefunden. Erwarte eines von: " + ", ".join(ew_candidates))

    # Ergebnisfelder anlegen
    if new_field not in [f.name for f in arcpy.ListFields(bez_fc)]:
        arcpy.management.AddField(bez_fc, new_field, "DOUBLE", field_alias="Grünfläche m² pro EW")
    if new_field_1000 not in [f.name for f in arcpy.ListFields(bez_fc)]:
        arcpy.management.AddField(bez_fc, new_field_1000, "DOUBLE", field_alias="Grünfläche m² pro 1000 EW")

    # Berechnung
    expr1 = f"percap(!{field_area}!, !{ew_field}!)"
    expr2 = f"percap1000(!{field_area}!, !{ew_field}!)"
    code_block = """
def _to_float(x):
    try:
        return float(x)
    except:
        return 0.0
def percap(g, ew):
    g = _to_float(g); ew = _to_float(ew)
    return round(g/ew, 4) if ew>0 else 0.0
def percap1000(g, ew):
    g = _to_float(g); ew = _to_float(ew)
    return round((g/ew)*1000.0, 2) if ew>0 else 0.0
"""
    arcpy.management.CalculateField(bez_fc, new_field, expr1, "PYTHON3", code_block)
    arcpy.management.CalculateField(bez_fc, new_field_1000, expr2, "PYTHON3", code_block)

    return bez_fc, new_field, new_field_1000, ew_field


fc, f1, f2, ew = gruenflaeche_schritt3(TMP / "gruenflaeche")
print(fc, f1, f2, ew)


def gruenflaeche_schritt4_linien_und_punkte(
    out_dir_or_gdb,
    spacing_m=10.0,
    suffix=None,
    min_area=min_area,
    use_fixed_names=False
):
    # Helper
    def _min_area_suffix(x): 
        return f"ab{str(x).rstrip('0').rstrip('.').replace('.', '_')}"
    def _mk_dist_name(x):
        s = str(x).rstrip("0").rstrip(".").replace(".", "_")
        return f"{s}m"

    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    # GDB und Eingabe
    gdb = Path(out_dir_or_gdb)
    gdb = gdb if gdb.suffix.lower() == ".gdb" else (gdb / "gruenflaeche.gdb")
    if not arcpy.Exists(str(gdb)):
        raise RuntimeError(f"GDB nicht gefunden: {gdb}")

    if suffix is None:
        suffix = "abX" if use_fixed_names else _min_area_suffix(min_area)

    in_fc = str(gdb / f"gruen_{suffix}")
    if not arcpy.Exists(in_fc):
        raise RuntimeError(f"Eingabe-FC fehlt: {in_fc}")

    line_fc = str(gdb / "gruen_linie")
    pts_fc  = str(gdb / f"gruen_pts_{_mk_dist_name(spacing_m)}")

    # Alte Ergebnisse löschen
    for fc in (line_fc, pts_fc):
        if arcpy.Exists(fc):
            arcpy.management.Delete(fc)

    # 1) Polygon → Linie
    arcpy.management.PolygonToLine(in_fc, line_fc)

    # 2) Linie → Punkte (Abstand in Metern)
    arcpy.management.GeneratePointsAlongLines(
        line_fc,         # Eingabe-Linien
        pts_fc,          # Ausgabe-Punkte
        "DISTANCE",      # Punktplatzierung
        f"{spacing_m} Meters"  # Abstand
    )

    return line_fc, pts_fc


line_fc, pts_fc = gruenflaeche_schritt4_linien_und_punkte(
    out_dir_or_gdb=TMP / "gruenflaeche",
    spacing_m=50.0,     # Abstand in Metern
    min_area=min_area
)
print(line_fc)
print(pts_fc)


def gruenflaeche_schritt5_servicearea_clean(TMP, stadt,
                                            cutoff_m=300,
                                            spacing_m_used=5.0,
                                            min_area=min_area,
                                            use_fixed_names=False):
    def _min_area_suffix(x): return f"ab{str(x).rstrip('0').rstrip('.').replace('.', '_')}"
    def _spacing_suffix(x): return str(x).rstrip("0").rstrip(".").replace(".", "_")

    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    gdb = TMP / "gruenflaeche" / "gruenflaeche.gdb"
    if not arcpy.Exists(str(gdb)):
        raise RuntimeError(f"gruenflaeche.gdb nicht gefunden: {gdb}")

    # Punkte finden (z. B. gruen_pts_5m)
    ws_old = arcpy.env.workspace
    try:
        arcpy.env.workspace = str(gdb)
        want = f"gruen_pts_{_spacing_suffix(spacing_m_used)}m"
        fcs = arcpy.ListFeatureClasses() or []
        if want in fcs:
            pts_fc = str(gdb / want)
        else:
            cands = [fc for fc in fcs if fc.lower().startswith("gruen_pts")]
            if not cands:
                raise RuntimeError("Keine 'gruen_pts*' Featureclass in gruenflaeche.gdb gefunden.")
            pts_fc = str(gdb / cands[0])
    finally:
        arcpy.env.workspace = ws_old

    # ND + clean-Quelle
    nd_path = TMP / f"daten_{stadt}" / "wegenetz.gdb" / "wegenetz_fd" / "wegenetz_ND"
    if not arcpy.Exists(str(nd_path)):
        raise RuntimeError(f"Network Dataset nicht gefunden: {nd_path}")

    desc = arcpy.Describe(str(nd_path))
    clean_src = None
    for es in getattr(desc, "edgeSources", []) or []:
        if "clean" in es.name.lower():
            clean_src = es.name; break
    if not clean_src:
        # Fallback: erste Edge-Quelle
        clean_src = getattr(desc, "edgeSources", [])[0].name

    suffix = "abX" if use_fixed_names else _min_area_suffix(min_area)
    sa_fc  = str(gdb / f"gruen_sa_{int(cutoff_m)}m_{suffix}_merge")
    if arcpy.Exists(sa_fc):
        arcpy.management.Delete(sa_fc)

    # SA-Layer
    sa_lyr = arcpy.na.MakeServiceAreaAnalysisLayer(
        network_data_source=str(nd_path),
        layer_name="SA_gruenflaeche",
        travel_mode=None,
        travel_direction="FROM_FACILITIES",
        cutoffs=[float(cutoff_m)],
        output_type="POLYGONS",
        polygon_detail="HIGH",
        geometry_at_overlaps="DISSOLVE",
        geometry_at_cutoffs="RINGS",
        ignore_invalid_locations="SKIP"
    ).getOutput(0)

    # >>> robust: korrekten Facilities-Sublayer-Namen auslesen
    na_classes = arcpy.na.GetNAClassNames(sa_lyr)
    fac_sublayer = na_classes.get("Facilities")
    if not fac_sublayer:
        # Sicherheitsfallback: nimm den ersten SubLayer, der "Facil" enthält
        for k, v in na_classes.items():
            if "facil" in v.lower():
                fac_sublayer = v; break
    if not fac_sublayer:
        raise RuntimeError(f"Facilities-Sublayer nicht gefunden. Klassen: {na_classes}")

    # Facilities nur auf *_edges_clean mappen
    arcpy.na.AddLocations(
        in_network_analysis_layer=sa_lyr,
        sub_layer=fac_sublayer,
        in_table=pts_fc,
        field_mappings="",
        search_tolerance="50 Meters",
        search_criteria=[[clean_src, "SHAPE"]],
        append="CLEAR"
    )

    arcpy.na.Solve(sa_lyr)
    sa_polys = na_classes["SAPolygons"]
    arcpy.management.CopyFeatures(sa_polys, sa_fc)

    return sa_fc, str(nd_path), clean_src, pts_fc


sa_fc, nd_path, edge_src, pts_fc = gruenflaeche_schritt5_servicearea_clean(
    TMP=TMP, stadt=stadt, cutoff_m=300, spacing_m_used=5.0, min_area=min_area
)
print(sa_fc, nd_path, edge_src, pts_fc)


def gruenflaeche_schritt6_gebaeude_flag(
    TMP, stadt,
    src_fc=None,                       # << optional: direkter Pfad zur Quell-FC
    src_name="wohngebaeude_mit_bezirk",
    out_name="wohngebaeude_gruen",
    flag_field="gruen_300",
    sa_name=None                       
):
    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    gruen_gdb = TMP / "gruenflaeche" / "gruenflaeche.gdb"
    if not arcpy.Exists(str(gruen_gdb)):
        raise RuntimeError(f"gruenflaeche.gdb nicht gefunden: {gruen_gdb}")

    # --- Service-Area bestimmen ---
    if sa_name:
        sa_fc = str(gruen_gdb / sa_name)
        if not arcpy.Exists(sa_fc):
            raise RuntimeError(f"Service-Area nicht gefunden: {sa_fc}")
    else:
        ws_old = arcpy.env.workspace
        try:
            arcpy.env.workspace = str(gruen_gdb)
            cands = [fc for fc in (arcpy.ListFeatureClasses() or [])
                     if fc.lower().startswith("gruen_sa_") and fc.lower().endswith("_merge")]
            if not cands:
                raise RuntimeError("Keine gruen_sa_*_merge in gruenflaeche.gdb gefunden.")
            sa_fc = str(gruen_gdb / cands[0])
        finally:
            arcpy.env.workspace = ws_old

    # --- Quelle Wohngebäude finden ---
    if src_fc is None:
        base = TMP / f"daten_{stadt}"
        hits = []
        target = src_name.lower()
        pats = ["wohn", "gebae", "gebä", "bezirk"]  # einfache Muster

        for dirpath, dirnames, filenames in arcpy.da.Walk(str(base), datatype="FeatureClass"):
            for f in filenames:
                fl = f.lower()
                score = 0
                if fl == target: score = 100
                elif target in fl: score = 80
                elif all(p in fl for p in pats): score = 60
                elif "wohn" in fl and "bez" in fl: score = 50
                if score:
                    hits.append((score, str(Path(dirpath) / f), f))

        if not hits:
            raise RuntimeError(f"Keine passende FC für '{src_name}' unter {base} gefunden.")

        hits.sort(reverse=True, key=lambda x: x[0])
        src_fc = hits[0][1]
        print(f"ℹ️ Quelle erkannt: {hits[0][2]}  (Pfad gewählt wegen Score {hits[0][0]})")

    if not arcpy.Exists(src_fc):
        raise RuntimeError(f"Quell-FC existiert nicht: {src_fc}")

    # --- Ziel-FC in gruenflaeche.gdb ---
    out_fc = str(gruen_gdb / out_name)
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)

    # 1) Kopieren
    arcpy.management.CopyFeatures(src_fc, out_fc)

    # 2) Flag-Feld (SHORT) anlegen & 0 setzen
    if flag_field not in [f.name for f in arcpy.ListFields(out_fc)]:
        arcpy.management.AddField(out_fc, flag_field, "SHORT")
    arcpy.management.CalculateField(out_fc, flag_field, "0", "PYTHON3")

    # 3) Lagebezogene Auswahl: HAVE_THEIR_CENTER_IN
    b_lyr, sa_lyr = "bldg_lyr_s6", "sa_lyr_s6"
    for lyr in (b_lyr, sa_lyr):
        try: arcpy.management.Delete(lyr)
        except: pass
    arcpy.management.MakeFeatureLayer(out_fc, b_lyr)
    arcpy.management.MakeFeatureLayer(sa_fc,  sa_lyr)

    arcpy.management.SelectLayerByLocation(
        in_layer=b_lyr,
        overlap_type="HAVE_THEIR_CENTER_IN",
        select_features=sa_lyr,
        selection_type="NEW_SELECTION"
    )

    # 4) Flag = 1 für selektierte
    arcpy.management.CalculateField(b_lyr, flag_field, "1", "PYTHON3")
    arcpy.management.SelectLayerByAttribute(b_lyr, "CLEAR_SELECTION")

    print(f"✅ Gebäude kopiert → {out_fc}")
    print(f"✅ Feld '{flag_field}' gesetzt (1 = Zentrum innerhalb 300 m-SA)")
    return out_fc, sa_fc, flag_field, src_fc


out_fc, sa_fc, flag, used_src = gruenflaeche_schritt6_gebaeude_flag(
    TMP=TMP, stadt=stadt,
    src_fc=None,                       # wir suchen selbst
    src_name="wohngebaeude_mit_bezirk",
    out_name="wohngebaeude_gruen",
    flag_field="gruen_300",
    sa_name=None                       # nimm erste gruen_sa_*_merge
)
print("Quelle:", used_src)


def gruenflaeche_schritt7_bezirksergebnis(TMP, OUT, stadt,
                                           bldg_fc_name="wohngebaeude_gruen",
                                           bldg_flag_field="gruen_300",
                                           out_folder="gruenflaeche_ergebnisse",
                                           out_fc_name="gruenflaeche_ergebnis"):
    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    # 1) Eingaben
    daten_dir = TMP / f"daten_{stadt}"
    def _pick_bezirke(base):
        for p in base.glob("stadtbezirke_cut.shp"): return str(p)
        for p in base.rglob("*bezirke*_cut.shp"):   return str(p)
        for p in base.rglob("*bezirk*_cut.shp"):    return str(p)
        raise RuntimeError(f"Kein *_cut-Bezirks-Shapefile in {base} gefunden.")
    bez_src = _pick_bezirke(daten_dir)

    gruen_gdb = TMP / "gruenflaeche" / "gruenflaeche.gdb"
    bldg_fc = str(gruen_gdb / bldg_fc_name)
    if not arcpy.Exists(bldg_fc):
        raise RuntimeError(f"Gebäude-FC nicht gefunden: {bldg_fc}")
    if bldg_flag_field not in [f.name for f in arcpy.ListFields(bldg_fc)]:
        raise RuntimeError(f"Feld '{bldg_flag_field}' fehlt in {bldg_fc}")

    # 2) Output
    out_dir = OUT / out_folder
    out_dir.mkdir(parents=True, exist_ok=True)
    out_gdb = out_dir / f"{out_folder}.gdb"
    if not arcpy.Exists(str(out_gdb)):
        arcpy.management.CreateFileGDB(str(out_dir), out_gdb.name)
    out_fc = str(out_gdb / out_fc_name)
    if arcpy.Exists(out_fc):
        arcpy.management.Delete(out_fc)

    # 3) Bezirke kopieren
    arcpy.management.CopyFeatures(bez_src, out_fc)

    # 4) Schlüssel-Felder
    def _pick_field(fc, candidates):
        names = [f.name.lower() for f in arcpy.ListFields(fc)]
        for c in candidates:
            if c.lower() in names:
                return next(f.name for f in arcpy.ListFields(fc) if f.name.lower() == c.lower())
        return None
    name_cands = ["sbzname", "stadtbznam", "bezirk", "name"]
    nr_cands   = ["sbznr", "stadtbzr", "bez_nr", "bezirksnr", "bezirk_nr"]
    key_bez  = _pick_field(out_fc,  name_cands) or _pick_field(out_fc,  nr_cands)
    key_bldg = _pick_field(bldg_fc, name_cands) or _pick_field(bldg_fc, nr_cands)
    if not key_bez or not key_bldg:
        raise RuntimeError("Kein gemeinsames Feld für Zusammenführung gefunden (sbzname/sbznr o.ä.).")

    # 5) Statistik je Bezirk: SUM(gruen_300) und COUNT(OBJECTID)
    stats_tbl = str(out_gdb / "tmp_sum")
    if arcpy.Exists(stats_tbl):
        arcpy.management.Delete(stats_tbl)
    arcpy.analysis.Statistics(
        in_table=bldg_fc,
        out_table=stats_tbl,
        statistics_fields=[[bldg_flag_field, "SUM"], ["OBJECTID", "COUNT"]],
        case_field=key_bldg
    )
    sum_flag  = f"SUM_{bldg_flag_field}"
    cnt_total = "COUNT_OBJECTID"

    # 6) Zielfelder anlegen
    if "gruen_300" not in [f.name for f in arcpy.ListFields(out_fc)]:
        arcpy.management.AddField(out_fc, "gruen_300", "LONG")
    if "wohn_total" not in [f.name for f in arcpy.ListFields(out_fc)]:
        arcpy.management.AddField(out_fc, "wohn_total", "LONG")
    if "pro_in300" not in [f.name for f in arcpy.ListFields(out_fc)]:
        arcpy.management.AddField(out_fc, "pro_in300", "DOUBLE")

    # 7) Join der Statistiken an die Bezirke
    arcpy.management.JoinField(
        in_data=out_fc, in_field=key_bez,
        join_table=stats_tbl, join_field=key_bldg,
        fields=[sum_flag, cnt_total]
    )

    # 8) Werte berechnen (NULL -> 0; Prozent 2 Nachkommastellen)
    arcpy.management.CalculateField(out_fc, "gruen_300",
                                    f"0 if !{sum_flag}! == None else int(!{sum_flag}!)",
                                    "PYTHON3")
    arcpy.management.CalculateField(out_fc, "wohn_total",
                                    f"0 if !{cnt_total}! == None else int(!{cnt_total}!)",
                                    "PYTHON3")
    arcpy.management.CalculateField(
        out_fc, "pro_in300",
        "0.0 if !wohn_total! == 0 or !wohn_total! == None "
        "else round((!gruen_300! / float(!wohn_total!)) * 100.0, 2)",
        "PYTHON3"
    )

    # 9) Aufräumen
    try: arcpy.management.DeleteField(out_fc, [sum_flag, cnt_total])
    except: pass
    try: arcpy.management.Delete(stats_tbl)
    except: pass

    print(f"✅ Ergebnis geschrieben: {out_fc}")
    print(f"   • Felder: gruen_300, wohn_total, pro_in300")
    return out_fc


ergebnis_fc = gruenflaeche_schritt7_bezirksergebnis(TMP=TMP, OUT=OUT, stadt=stadt)
print("Output:", ergebnis_fc)


import arcpy, csv
from pathlib import Path

def gruenflaeche_schritt7b_join_indikator(TMP, OUT, stadt,
                                           src_fc_name="stadtbezirke_gruenfl",
                                           indikator_field_candidates=("GRUENQM_PRO_EW",),
                                           indikator_alias_candidates=("Grünfläche m² pro EW",),
                                           out_folder="gruenflaeche_ergebnisse",
                                           out_fc_name="gruenflaeche_ergebnis"):
    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    # Pfade
    src_gdb = TMP / "gruenflaeche" / "gruenflaeche.gdb"
    src_fc  = str(src_gdb / src_fc_name)
    if not arcpy.Exists(src_fc):
        raise RuntimeError(f"Quelle nicht gefunden: {src_fc}")

    out_gdb = OUT / out_folder / f"{out_folder}.gdb"
    tgt_fc  = str(out_gdb / out_fc_name)
    if not arcpy.Exists(tgt_fc):
        raise RuntimeError(f"Ziel nicht gefunden: {tgt_fc}")

    # Hilfen
    def _pick_field_by_name_or_alias(fc, name_cands=(), alias_cands=()):
        fields = arcpy.ListFields(fc)
        # 1) exakte Namen
        for cand in name_cands:
            for f in fields:
                if f.name.lower() == cand.lower():
                    return f.name
        # 2) per Alias (ohne Umlaute/Spaces grob vergleichen)
        def norm(s):
            return (s or "").lower().replace("ä","ae").replace("ö","oe").replace("ü","ue") \
                                  .replace("ß","ss").replace("²","2").replace(" ", "").replace("_","")
        norm_map = {f.name: norm(f.aliasName) for f in fields}
        for a in alias_cands:
            na = norm(a)
            for fname, falias in norm_map.items():
                if falias == na:
                    return fname
        return None

    def _pick_key(fc):
        cands_name = ["sbzname","stadtbznam","bezirk","name"]
        cands_nr   = ["sbznr","stadtbzr","bez_nr","bezirksnr","bezirk_nr"]
        names = [f.name.lower() for f in arcpy.ListFields(fc)]
        for c in cands_name + cands_nr:
            if c in names:
                return next(f.name for f in arcpy.ListFields(fc) if f.name.lower()==c)
        return None

    # gemeinsames Join-Schlüsselfeld finden
    key_src = _pick_key(src_fc)
    key_tgt = _pick_key(tgt_fc)
    if not key_src or not key_tgt:
        raise RuntimeError("Kein Schlüssel für Join gefunden (sbzname/sbznr o.ä.).")

    # Kennzahlenfeld im Quell-FC bestimmen
    indikator_field = _pick_field_by_name_or_alias(src_fc,
                        indikator_field_candidates, indikator_alias_candidates)
    if not indikator_field:
        raise RuntimeError("Indikatorfeld nicht gefunden (z. B. 'GRUENQM_PRO_EW').")

    # Join durchführen (fügt Feld mit gleichem Namen hinzu)
    arcpy.management.JoinField(
        in_data=tgt_fc, in_field=key_tgt,
        join_table=src_fc, join_field=key_src,
        fields=[indikator_field]
    )

    print(f"✅ Join ok → Feld '{indikator_field}' aus {src_fc} an {tgt_fc} (über {key_src} → {key_tgt})")

    # === CSV-Export hinzufügen ===
    csv_dir = OUT / out_folder
    csv_dir.mkdir(parents=True, exist_ok=True)
    csv_path = csv_dir / "gruenflaeche_ergebnis.csv"

    field_objs = arcpy.ListFields(tgt_fc)
    fields = [f.name for f in field_objs if f.type not in ("Geometry", "Raster")]

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(fields)
        with arcpy.da.SearchCursor(tgt_fc, fields) as cur:
            for row in cur:
                writer.writerow(row)

    print(f"📝 CSV exportiert: {csv_path}")

    return tgt_fc, indikator_field


res = gruenflaeche_schritt7b_join_indikator(TMP=TMP, OUT=OUT, stadt=stadt)
tgt_fc, fld = res[:2]  # ersten zwei Werte


# -*- coding: utf-8 -*- 
import os, json
from pathlib import Path
import arcpy

arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

def gruenflaeche_schritt8_export_und_karte(
    TMP, OUT, stadt, sbzname,
    out_folder="gruenflaeche_ergebnisse",
    gdb_name="gruenflaeche.gdb",
    bldg_fc_name="wohngebaeude_gruen",          # aus Schritt 6
    bldg_flag_field="gruen_300",                # 1 = Zentrum im 300m-SA
    ergebnis_fc_name="gruenflaeche_ergebnis",   # aus Schritt 7 (+ 7b)
    indikator_field_candidates=("GRUENQM_PRO_EW",),
    name_field_hint_candidates=("Name","SBZNAME","Stadtbznam","Bezirk","Bez_Name")
):
    # -------------------- Pfade / Quellen --------------------
    TMP = Path(TMP); OUT = Path(OUT)
    gruen_gdb = TMP / "gruenflaeche" / gdb_name
    if not arcpy.Exists(str(gruen_gdb)):
        raise RuntimeError(f"gruenflaeche.gdb nicht gefunden: {gruen_gdb}")
    
    # SA-FC (erste gruen_sa_*_merge)
    ws_old = arcpy.env.workspace
    try:
        arcpy.env.workspace = str(gruen_gdb)
        sa_cands = [fc for fc in (arcpy.ListFeatureClasses() or [])
                    if fc.lower().startswith("gruen_sa_") and fc.lower().endswith("_merge")]
        sa_fc = str(gruen_gdb / sa_cands[0]) if sa_cands else None
    finally:
        arcpy.env.workspace = ws_old

    # Gebäude-FC (Schritt 6)
    bldg_fc = str(gruen_gdb / bldg_fc_name)
    if not arcpy.Exists(bldg_fc):
        raise RuntimeError(f"Gebäude-FC fehlt: {bldg_fc}")
    if bldg_flag_field not in [f.name for f in arcpy.ListFields(bldg_fc)]:
        raise RuntimeError(f"Feld '{bldg_flag_field}' fehlt in {bldg_fc}")

    # Ergebnis-FC (Schritt 7 + 7b)
    out_gdb = OUT / out_folder / f"{out_folder}.gdb"
    ergebnis_fc = str(out_gdb / ergebnis_fc_name)
    if not arcpy.Exists(ergebnis_fc):
        raise RuntimeError(f"Ergebnis-FC fehlt: {ergebnis_fc}")

    # Feld-Finder
    def _pick_field_by_name_or_alias(fc, name_cands=()):
        fields = arcpy.ListFields(fc)
        for cand in name_cands:
            for f in fields:
                if f.name.lower() == cand.lower():
                    return f.name
        def norm(s):
            return (s or "").lower().replace("ä","ae").replace("ö","oe").replace("ü","ue") \
                                    .replace("ß","ss").replace("²","2").replace(" ", "").replace("_","")
        norm_map = {f.name: norm(f.aliasName) for f in fields}
        for a in name_cands:
            na = norm(a)
            for fname, falias in norm_map.items():
                if falias == na:
                    return fname
        return None

    indikator_field = _pick_field_by_name_or_alias(ergebnis_fc, indikator_field_candidates)
    if not indikator_field:
        raise RuntimeError("Indikatorfeld (z. B. 'GRUENQM_PRO_EW') im Ergebnis-FC nicht gefunden.")

    def _pick_name_field(fc):
        names = [f.name for f in arcpy.ListFields(fc)]
        for cand in name_field_hint_candidates:
            if cand in names: return cand
        for f in arcpy.ListFields(fc):
            if f.type == "String" and "name" in f.name.lower():
                return f.name
        return names[0] if names else None

    fc_name_field = _pick_name_field(ergebnis_fc)
    if not fc_name_field:
        raise RuntimeError("Kein Namensfeld im Ergebnis-FC gefunden.")

    # -------------------- Export-Ziele --------------------
    exp_dir = OUT / out_folder / "exports_geojson"
    exp_dir.mkdir(parents=True, exist_ok=True)

    GJ_DISTRICTS    = str(exp_dir / "bezirke.geojson")
    GJ_SA_POLY      = str(exp_dir / "sa_polygon_300m.geojson")
    GJ_ALL_BLDG     = str(exp_dir / "wohngebaeude.geojson")
    GJ_GRUEN_BLDG   = str(exp_dir / "wohngebaeude_mit_gruenzugang.geojson")
    GJ_BLDG_OHNE    = str(exp_dir / "wohngebaeude_ohne_gruenzugang.geojson")
    GJ_GRUEN_AB1    = str(exp_dir / "gruen_ab1.geojson")  # Grünflächen ≥ 1 ha
    GJ_DIST_WITHVAL = str(exp_dir / "bezirke_with_stats.geojson")
    HTML_OUT        = str(exp_dir / "gruenzugang_interaktiv_popup.html")

    # -------------------- Feature-Exports -> GeoJSON (WGS84) --------------------
    def to_geojson_wgs84(in_fc, out_path):
        arcpy.conversion.FeaturesToJSON(
            in_features=in_fc,
            out_json_file=out_path,
            geoJSON="GEOJSON",
            outputToWGS84="WGS84"
        )

    # 1) Bezirke
    to_geojson_wgs84(ergebnis_fc, GJ_DISTRICTS)

    # 2) SA-Polygon (falls vorhanden)
    if sa_fc and arcpy.Exists(sa_fc):
        to_geojson_wgs84(sa_fc, GJ_SA_POLY)

    # 3) Alle Wohngebäude – per Dissolve auf EIN Objekt reduzieren
    tmp_all_diss = str(gruen_gdb / "_tmp_bldg_all_diss")
    if arcpy.Exists(tmp_all_diss):
        arcpy.management.Delete(tmp_all_diss)
    arcpy.management.Dissolve(
        in_features=bldg_fc,
        out_feature_class=tmp_all_diss,
        dissolve_field="",          # keine Felder -> alles zu einem Objekt
        multi_part="MULTI_PART"
    )
    to_geojson_wgs84(tmp_all_diss, GJ_ALL_BLDG)

    # 4) Gebäude mit/ohne Grünzugang (Selektion + Dissolve + Export)
    lyr = "lyr_bldg_flag"
    if arcpy.Exists(lyr):
        arcpy.management.Delete(lyr)
    arcpy.management.MakeFeatureLayer(bldg_fc, lyr)

    # --- mit Grünzugang ---
    arcpy.management.SelectLayerByAttribute(
        lyr, "NEW_SELECTION",
        f"{arcpy.AddFieldDelimiters(lyr, bldg_flag_field)} = 1"
    )
    tmp_mit_diss = str(gruen_gdb / "_tmp_bldg_mit_diss")
    if arcpy.Exists(tmp_mit_diss):
        arcpy.management.Delete(tmp_mit_diss)
    arcpy.management.Dissolve(
        in_features=lyr,
        out_feature_class=tmp_mit_diss,
        dissolve_field="",
        multi_part="MULTI_PART"
    )
    to_geojson_wgs84(tmp_mit_diss, GJ_GRUEN_BLDG)

    # --- ohne Grünzugang ---
    arcpy.management.SelectLayerByAttribute(
        lyr, "NEW_SELECTION",
        f"{arcpy.AddFieldDelimiters(lyr, bldg_flag_field)} = 0"
    )
    tmp_ohne_diss = str(gruen_gdb / "_tmp_bldg_ohne_diss")
    if arcpy.Exists(tmp_ohne_diss):
        arcpy.management.Delete(tmp_ohne_diss)
    arcpy.management.Dissolve(
        in_features=lyr,
        out_feature_class=tmp_ohne_diss,
        dissolve_field="",
        multi_part="MULTI_PART"
    )
    to_geojson_wgs84(tmp_ohne_diss, GJ_BLDG_OHNE)

    # Clean-up
    for t in (lyr, tmp_all_diss, tmp_mit_diss, tmp_ohne_diss):
        try:
            arcpy.management.Delete(t)
        except:
            pass

    # 5) optionale Grünflächen ≥ 1 ha (FC "gruen_ab1")
    gruen_ab1_fc = None
    ws_old = arcpy.env.workspace
    try:
        arcpy.env.workspace = str(gruen_gdb)
        for fc in (arcpy.ListFeatureClasses() or []):
            lname = fc.lower()
            if lname == "gruen_ab1" or ("gruen" in lname and "ab1" in lname):
                gruen_ab1_fc = str(gruen_gdb / fc)
                break
    finally:
        arcpy.env.workspace = ws_old

    if gruen_ab1_fc and arcpy.Exists(gruen_ab1_fc):
        to_geojson_wgs84(gruen_ab1_fc, GJ_GRUEN_AB1)

    # -------------------- Statistik aus Ergebnis-FC in GeoJSON schreiben --------------------
    for req in ("gruen_300", "wohn_total", "pro_in300"):
        if req not in [f.name for f in arcpy.ListFields(ergebnis_fc)]:
            raise RuntimeError(f"Ergebnis-Feld '{req}' fehlt in {ergebnis_fc}")

    def fmt_dez(x, nd=2):
        try:
            return f"{float(x):.{nd}f}".replace(".", ",")
        except:
            return "0,00"

    def fmt_int_de(x):
        try:
            n = int(round(float(x or 0)))
            return f"{n:,}".replace(",", ".")
        except:
            return "0"

    with open(GJ_DISTRICTS, "r", encoding="utf-8") as f:
        gj = json.load(f)

    stats_by_name = {}
    with arcpy.da.SearchCursor(
        ergebnis_fc,
        ["gruen_300", "wohn_total", "pro_in300", fc_name_field, indikator_field]
    ) as cur:
        for gruen300, wohn_total, pro_in300, name_val, ind_val in cur:
            nm = (str(name_val) if name_val is not None else "").strip()
            if nm:
                stats_by_name[nm] = {
                    "total": int(wohn_total or 0),
                    "mit":   int(gruen300 or 0),
                    "p_mit": float(pro_in300 or 0.0),
                    "p_ohne": max(0.0, 100.0 - float(pro_in300 or 0.0)),
                    "ind": float(ind_val) if ind_val not in (None, "") else 0.0
                }

    prop_name_keys = ["Name", "name", fc_name_field]
    for feat in gj.get("features", []):
        props = feat.setdefault("properties", {})
        nm = ""
        for key in prop_name_keys:
            if key in props and props[key] not in (None, ""):
                nm = str(props[key]).strip()
                break
        if not nm:
            nm = props[fc_name_field] = props.get(fc_name_field, "")

        s = stats_by_name.get(nm)
        if s:
            props["Total_Gebaeude"]  = s["total"]
            props["Mit_Gruenzugang"] = s["mit"]
            props["Prozent_mit"]     = f'{s["p_mit"]:.2f}'
            props["Prozent_ohne"]    = f'{s["p_ohne"]:.2f}'
            props["GRUENQM_PRO_EW"]  = round(s["ind"], 4)
            props["Anteil_mit_fmt"]  = fmt_dez(s["p_mit"], 2)
            props["Gruen_qm_ew_fmt"] = fmt_int_de(s["ind"])
        else:
            props.update({
                "Total_Gebaeude": 0,
                "Mit_Gruenzugang": 0,
                "Prozent_mit": "0.00",
                "Prozent_ohne": "0.00",
                "GRUENQM_PRO_EW": 0.0,
                "Anteil_mit_fmt": "0,00",
                "Gruen_qm_ew_fmt": "0"
            })

    with open(GJ_DIST_WITHVAL, "w", encoding="utf-8") as f:
        json.dump(gj, f, ensure_ascii=False)

    # -------------------- Kartenmittelpunkt korrekt (WGS84) --------------------
    try:
        tmp_fc = arcpy.management.Project(
            ergebnis_fc, "in_memory/tmp_wgs84", arcpy.SpatialReference(4326)
        )
        ext = arcpy.Describe(tmp_fc).extent
        center_latlon = [(ext.YMin + ext.YMax) / 2.0, (ext.XMin + ext.XMax) / 2.0]
        arcpy.management.Delete(tmp_fc)
    except Exception as e:
        print("⚠️  Konnte WGS84-Zentrum nicht berechnen:", e)
        center_latlon = [51.3, 10.0]

    # -------------------- Folium-Karte --------------------
    try:
        import folium
    except ImportError:
        raise RuntimeError("Folium fehlt (conda install -c conda-forge folium).")

    # Basiskarte ohne Eintrag im LayerControl
    m = folium.Map(location=center_latlon, zoom_start=12, tiles=None)
    folium.TileLayer(
        "cartodbpositron",
        name=None,
        control=False
    ).add_to(m)

    # Farben/Styles
    CLR_SA, CLR_GR_AB1 = "#2CA25F", "#7AD151"
    CLR_BLDG_OHNE, CLR_BLDG_MIT = "#BB4444", "#2B8CBE"
    CLR_BEZ, CLR_CIRC = "#111111", "#006D2C"

    def style_sa(_f):
        return {"color": CLR_SA, "weight": 1.0, "fillColor": CLR_SA, "fillOpacity": 0.25}

    def style_gruen(_f):
        return {"color": CLR_GR_AB1, "weight": 0.7, "fillColor": CLR_GR_AB1, "fillOpacity": 0.45}

    def style_bldg_ohne(_f):
        return {"color": CLR_BLDG_OHNE, "weight": 0.3, "fillColor": CLR_BLDG_OHNE, "fillOpacity": 0.45}

    def style_bldg_mit(_f):
        return {"color": CLR_BLDG_MIT, "weight": 0.4, "fillColor": CLR_BLDG_MIT, "fillOpacity": 0.65}

    # Bezirke – Umriss + Hover wie bei Verstädterung/Umwelt
    def style_bez(_f):
        return {"color": CLR_BEZ, "weight": 2.0, "opacity": 1.0, "fillOpacity": 0.0}

    def highlight_bez(_f):
        return {"color": "#2563EB", "weight": 3.2, "opacity": 1.0, "fillOpacity": 0.0}

    # Titel mit Stadt + Einwohnende
    m.get_root().html.add_child(folium.Element(f"""
    <div style="position: fixed; top: 10px; left: 50%; transform: translateX(-50%);
        z-index: 1000; background: rgba(193,240,200,0.95); padding: 8px 14px; border-radius: 10px;
        border: 1px solid #ddd; box-shadow: 0 1px 4px rgba(0,0,0,0.18);
        font-family: system-ui, Segoe UI, Arial; font-size: 28px; font-weight: 600;">
        Grünflächenzugang und Verfügbarkeit – {stadt}
    </div>"""))

    def popup_html(props):
        bez = props.get(sbzname) or props.get(fc_name_field) or "(Bezirk)"
        anteil = props.get("Anteil_mit_fmt", "0,00")
        qm_ew  = props.get("Gruen_qm_ew_fmt", "0")
        return f"""
        <div style="font-family:system-ui,'Segoe UI',Arial;font-size:12px;line-height:1.35;">
          <h4 style="margin:0 0 8px;font-size:14px;">{bez}</h4>
          <table style="width:100%;border-collapse:collapse;margin-top:4px;">
            <tr>
              <td style="padding:2px 8px 2px 0;">Grünflächenzugang innerhalb von 300 m</td>
              <td style="padding:2px 0;text-align:right;">{anteil} %</td>
            </tr>
            <tr>
              <td style="padding:2px 8px 2px 0;">Grünfläche pro EW</td>
              <td style="padding:2px 0;text-align:right;">{qm_ew} m²</td>
            </tr>
          </table>
        </div>"""

    # Panes – Bezirke unter Popups, Kreise drüber
    try:
        folium.map.CustomPane("circles", z_index=650).add_to(m)
        folium.map.CustomPane("districts_top", z_index=450).add_to(m)
    except Exception:
        pass

    # Bezirke – immer sichtbar, nicht schaltbar
    fg_bezirke = folium.FeatureGroup(name="Stadtbezirke (Umriss)", show=True, control=False)

    with open(GJ_DIST_WITHVAL, "r", encoding="utf-8") as f:
        gj_for_layer = json.load(f)

    for feat in gj_for_layer["features"]:
        bezname = feat["properties"].get("Name") or feat["properties"].get(fc_name_field, "")
        folium.GeoJson(
            feat,
            style_function=style_bez,
            tooltip=folium.Tooltip(f"Bezirk: {bezname}"),
            popup=folium.Popup(popup_html(feat["properties"]), max_width=520),
            pane="districts_top"
        ).add_to(fg_bezirke)

    fg_bezirke.add_to(m)

    # Flächen/Gebäude – Reihenfolge für LayerControl: Grünflächen, Zugang, Wohngebäude
    if os.path.exists(GJ_SA_POLY):
        folium.GeoJson(
            GJ_SA_POLY,
            name="Zugang 300 m",
            style_function=style_sa
        ).add_to(m)
        
    if os.path.exists(GJ_GRUEN_AB1):
        folium.GeoJson(
            GJ_GRUEN_AB1,
            name="Grünflächen ≥ 1 ha",
            style_function=style_gruen
        ).add_to(m)

    if os.path.exists(GJ_GRUEN_BLDG):
        folium.GeoJson(
            GJ_GRUEN_BLDG,
            name="Wohngebäude mit Grünzugang",
            style_function=style_bldg_mit
        ).add_to(m)

    if os.path.exists(GJ_BLDG_OHNE):
        folium.GeoJson(
            GJ_BLDG_OHNE,
            name="Wohngebäude ohne Grünzugang",
            style_function=style_bldg_ohne
        ).add_to(m)

    # Kreise nach GRUENQM_PRO_EW
    def polygon_centroid(geom):
        def ring_centroid(coords):
            area2 = 0.0; cx = 0.0; cy = 0.0
            pts = coords[:]
            if pts and pts[0] != pts[-1]:
                pts.append(pts[0])
            for i in range(len(pts) - 1):
                x1, y1 = pts[i]; x2, y2 = pts[i + 1]
                cross = x1 * y2 - x2 * y1
                area2 += cross
                cx += (x1 + x2) * cross
                cy += (y1 + y2) * cross
            if abs(area2) < 1e-9:
                xs = [p[0] for p in coords]; ys = [p[1] for p in coords]
                return (sum(xs) / len(xs), sum(ys) / len(ys))
            area = area2 / 2.0
            return (cx / (6 * area), cy / (6 * area))

        gtype = geom.get("type")
        if gtype == "Polygon":
            return ring_centroid(geom["coordinates"][0][:])
        elif gtype == "MultiPolygon":
            cxs, cys, As = [], [], []
            for poly in geom["coordinates"]:
                cx, cy = ring_centroid(poly[0][:])
                pts = poly[0][:]
                if pts and pts[0] != pts[-1]:
                    pts.append(pts[0])
                area2 = 0.0
                for i in range(len(pts) - 1):
                    x1, y1 = pts[i]; x2, y2 = pts[i + 1]
                    area2 += x1 * y2 - x2 * y1
                A = abs(area2) / 2.0
                cxs.append(cx); cys.append(cy); As.append(max(A, 1e-6))
            A_sum = sum(As)
            return (sum(cx * a for cx, a in zip(cxs, As)) / A_sum,
                    sum(cy * a for cy, a in zip(cys, As)) / A_sum)
        else:
            coords = geom.get("coordinates", [])
            if isinstance(coords, list) and coords and isinstance(coords[0], (int, float)):
                return tuple(coords[:2])
            return (0.0, 0.0)

    def add_qm_per_ew_circles(map_obj, districts_gj_path, field_name="GRUENQM_PRO_EW"):
        with open(districts_gj_path, "r", encoding="utf-8") as f:
            gjd = json.load(f)

        values = []
        for feat in gjd.get("features", []):
            v = feat.get("properties", {}).get(field_name)
            try:
                if v is not None:
                    values.append(float(v))
            except:
                pass
        if not values:
            return

        vmin, vmax = min(values), max(values)

        def radius_for(v):
            if vmax - vmin < 1e-9:
                return 12
            return 6 + 22 * ((v - vmin) / (vmax - vmin))

        fg = folium.FeatureGroup(
            name="Grünfläche m² pro Einwohner (Kreise)",
            show=True
        )
        for feat in gjd.get("features", []):
            props = feat.get("properties", {})
            v = props.get(field_name)
            try:
                v = float(v)
            except:
                continue
            cx, cy = polygon_centroid(feat.get("geometry", {}))
            folium.CircleMarker(
                location=[cy, cx],
                radius=radius_for(v),
                color=CLR_CIRC,
                fill=True, fill_color=CLR_CIRC, fill_opacity=1.0,
                opacity=1.0, weight=1.2,
                pane="circles",
                tooltip=f"{props.get('Name') or props.get(fc_name_field,'(Bezirk)')}: ~{v:.2f} m²/EW",
                popup=folium.Popup(popup_html(props), max_width=520)
            ).add_to(fg)
        fg.add_to(map_obj)

    add_qm_per_ew_circles(m, GJ_DIST_WITHVAL, "GRUENQM_PRO_EW")
    for feat in gj_for_layer["features"]:
        props = feat["properties"]
        bezname = props.get(sbzname) or props.get(fc_name_field) or props.get("Name", "")
        folium.GeoJson(
            feat,
            style_function=style_bez,
            highlight_function=highlight_bez,
            tooltip=folium.Tooltip(f"{bezname}", sticky=True),
            popup=folium.Popup(popup_html(props), max_width=520),
            pane="districts_top"
        ).add_to(fg_bezirke)

    # Legende + LayerControl (Reihenfolge: Grünflächen, Zugang, Wohngebäude)
    legend_html = f"""
    <div style="position: fixed; bottom: 14px; left: 14px; z-index: 999;
        background: rgba(255,255,255,0.95); padding: 10px 12px;
        border: 1px solid #ccc; border-radius: 8px;
        box-shadow: 0 1px 4px rgba(0,0,0,0.18);
        font-family: system-ui, 'Segoe UI', Arial; font-size: 12px;">
      <div style="font-weight:600; margin-bottom:6px;">Legende</div>
      <div style="display:flex;align-items:center;gap:8px;margin:3px 0;">
        <span style="display:inline-block;width:20px;height:0;border-top:2px solid #111;"></span>
        <span>Stadtbezirke (Umriss)</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin:3px 0;">
        <span style="display:inline-block;width:16px;height:12px;background:{CLR_GR_AB1};border:1px solid #222"></span>
        <span>Grünflächen ≥ 1 ha</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin:3px 0;">
        <span style="display:inline-block;width:16px;height:12px;background:{CLR_SA};border:1px solid #222"></span>
        <span>Zugang 300 m</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin:3px 0;">
        <span style="display:inline-block;width:16px;height:12px;background:{CLR_BLDG_MIT};border:1px solid #222"></span>
        <span>Wohngebäude mit Grünzugang</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin:3px 0;">
        <span style="display:inline-block;width:16px;height:12px;background:{CLR_BLDG_OHNE};border:1px solid #222"></span>
        <span>Wohngebäude ohne Grünzugang</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin:6px 0 0 0;">
        <span style="display:inline-block;width:12px;height:12px;border-radius:50%; background:{CLR_CIRC};border:1px solid #222"></span>
        <span>Grünfläche m² pro Einwohner (Kreisgröße)</span>
      </div>
    </div>"""
    m.get_root().html.add_child(folium.Element(legend_html))

    folium.LayerControl(collapsed=False, position="topright").add_to(m)

    m.save(HTML_OUT)

    print("✅ Interaktive Karte gespeichert:", HTML_OUT)
    print("🗺️  GeoJSON exportiert nach:", exp_dir)
    print(f"ℹ  Namensfeld im Ergebnis-FC: {fc_name_field}")
    return {
        "html": HTML_OUT,
        "geojson": {
            "bezirke_raw": GJ_DISTRICTS,
            "bezirke_with_stats": GJ_DIST_WITHVAL,
            "sa": GJ_SA_POLY if os.path.exists(GJ_SA_POLY) else None,
            "all_bldg": GJ_ALL_BLDG,
            "bldg_mit": GJ_GRUEN_BLDG,
            "bldg_ohne": GJ_BLDG_OHNE,
            "gruen_ab1": GJ_GRUEN_AB1 if os.path.exists(GJ_GRUEN_AB1) else None
        },
        "fields": {"indikator": indikator_field, "bez_name": fc_name_field}
    }

# ---- Aufruf (wenn TMP, OUT, stadt gesetzt sind) ----
res = gruenflaeche_schritt8_export_und_karte(
    TMP=TMP,
    OUT=OUT,
    stadt=stadt,
    sbzname=sbzname,
    bldg_fc_name="wohngebaeude_gruen",
    bldg_flag_field="gruen_300",
    ergebnis_fc_name="gruenflaeche_ergebnis",
    indikator_field_candidates=("GRUENQM_PRO_EW",),
    name_field_hint_candidates=("Name","SBZNAME","Stadtbznam","Bezirk","Bez_Name")
)

print("HTML:", res["html"])
print("GeoJSON:", res["geojson"])
print("Felder:", res["fields"])


# Kürzel für die Suche (kannst du beim Aufruf überschreiben)


VERSTAEDT_NAMES = [
    "wohn","flug","stras","bestatt","indus","freiz","lager",
    "schiff","bahn","kultur","oeff","naher","sport","versorg"
]

def verstaedterung_schritt1_intersect(
    TMP, stadt,
    stadtbezirke_fc=None,                 # optional direkter Pfad
    names=VERSTAEDT_NAMES,
    in_gdb_name="cut.gdb",
    out_folder="verstaedterung",
    out_gdb_name="verstaedterung.gdb"
):
    """
    Sucht in TMP/daten_{stadt} nach 'main*{token}*(_cut).shp' und FCs in cut.gdb mit
    Namen, die mit 'main' beginnen und den Token enthalten. Intersect mit den Stadtbezirken,
    Ergebnisse nach TMP/verstaedterung (SHP + GDB).
    """
    import arcpy, os
    from pathlib import Path

    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    TMP = Path(TMP)
    daten_dir = TMP / f"daten_{stadt}"
    out_dir   = TMP / out_folder
    out_dir.mkdir(parents=True, exist_ok=True)

    gdb_out = out_dir / out_gdb_name
    if not arcpy.Exists(str(gdb_out)):
        arcpy.management.CreateFileGDB(str(out_dir), gdb_out.name)

    # Stadtbezirke finden (falls nicht übergeben)
    if not stadtbezirke_fc:
        for p in list(daten_dir.glob("stadtbezirke*_cut.shp")) + \
                 list(daten_dir.rglob("*bezirke*_cut.shp")) + \
                 list(daten_dir.rglob("*bezirk*_cut.shp")):
            stadtbezirke_fc = str(p); break
    if not stadtbezirke_fc:
        raise RuntimeError(f"Kein Stadtbezirks-Shapefile unter {daten_dir} gefunden.")

    created = []

    # ---------- 1) SHP: rekursiv 'main*{token}*(_cut).shp' ----------
    tokens = [t.lower() for t in names]
    for shp in daten_dir.rglob("*.shp"):
        n = shp.name.lower()
        if not n.startswith("main"):            # muss mit main beginnen
            continue
        if not any(t in n for t in tokens):     # muss Token enthalten
            continue
        # optionaler _cut-Suffix – wenn existiert, bevorzugen; ansonsten nehmen wir was da ist
        out_shp = out_dir / (shp.stem.replace("_cut", "") + "_sbz.shp")
        arcpy.analysis.Intersect([stadtbezirke_fc, str(shp)], str(out_shp))
        created.append(str(out_shp))
        print(f"✅ Intersect (SHP): {shp.name} → {out_shp.name}")

    # ---------- 2) GDB: FCs in cut.gdb mit 'main' + Token ----------
    in_gdb = daten_dir / in_gdb_name
    if arcpy.Exists(str(in_gdb)):
        ws_old = arcpy.env.workspace
        try:
            arcpy.env.workspace = str(in_gdb)
            for fc in arcpy.ListFeatureClasses() or []:
                lc = fc.lower()
                if lc.startswith("main") and any(t in lc for t in tokens):
                    src_fc = os.path.join(str(in_gdb), fc)
                    out_fc = os.path.join(str(gdb_out), fc.replace("_cut", "") + "_sbz")
                    arcpy.analysis.Intersect([stadtbezirke_fc, src_fc], out_fc)
                    created.append(out_fc)
                    print(f"✅ Intersect (GDB): {fc} → {os.path.basename(out_fc)}")
        finally:
            arcpy.env.workspace = ws_old

    print(f"✅ Intersect fertig. Objekte: {len(created)}")
    return str(gdb_out), created



def verstaedterung_schritt2_dissolve(
    TMP, sbzname_field, sbznr_field,
    out_folder="verstaedterung", out_gdb_name="verstaedterung.gdb"
):
    import arcpy, os, re
    from pathlib import Path

    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    TMP = Path(TMP)
    out_dir = TMP / out_folder
    out_gdb = out_dir / out_gdb_name
    if not arcpy.Exists(str(out_gdb)):
        arcpy.management.CreateFileGDB(str(out_dir), out_gdb.name)

    def _find_field(fc, prefer):
        names = [f.name for f in arcpy.ListFields(fc)]
        # exakt?
        for n in names:
            if n.lower() == prefer.lower():
                return n
        # Varianten wie prefer_1, prefer_2 …
        cand = [n for n in names if n.lower().startswith(prefer.lower()+"_")]
        return cand[0] if cand else None

    created = []

    # 1) SHP
    for shp in out_dir.glob("*_sbz.shp"):
        name_f = _find_field(str(shp), sbzname_field) or sbzname_field
        nr_f   = _find_field(str(shp), sbznr_field)   or sbznr_field
        out_shp = out_dir / f"{shp.stem}_diss.shp"
        if arcpy.Exists(str(out_shp)): arcpy.management.Delete(str(out_shp))
        arcpy.management.Dissolve(
            in_features=str(shp),
            out_feature_class=str(out_shp),
            dissolve_field=[name_f, nr_f]
        )
        created.append(str(out_shp))
        print(f"• Dissolve (SHP): {shp.name} via ({name_f},{nr_f})")

    # 2) GDB
    if arcpy.Exists(str(out_gdb)):
        ws_old = arcpy.env.workspace
        try:
            arcpy.env.workspace = str(out_gdb)
            for fc in arcpy.ListFeatureClasses("*_sbz") or []:
                name_f = _find_field(fc, sbzname_field) or sbzname_field
                nr_f   = _find_field(fc, sbznr_field)   or sbznr_field
                out_fc = fc.replace("_sbz", "_diss")
                if arcpy.Exists(out_fc): arcpy.management.Delete(out_fc)
                arcpy.management.Dissolve(
                    in_features=fc,
                    out_feature_class=out_fc,
                    dissolve_field=[name_f, nr_f]
                )
                created.append(os.path.join(str(out_gdb), out_fc))
                print(f"• Dissolve (GDB): {fc} via ({name_f},{nr_f}) → {out_fc}")
        finally:
            arcpy.env.workspace = ws_old

    print(f"✅ Dissolve fertig. Objekte: {len(created)}")
    return str(out_gdb), created


# 1) Intersect (jetzt in daten_{stadt} suchend)
gdb_out, fc_list = verstaedterung_schritt1_intersect(TMP=TMP, stadt=stadt)

# 2) Auflösen (wie zuvor)
gdb_out2, diss_list = verstaedterung_schritt2_dissolve(TMP=TMP, sbzname_field=sbzname, sbznr_field=sbznr)


def verstaedterung_schritt3_attach_area(
    TMP, stadtbezirke_fc, sbzname, sbznr,
    out_folder="verstaedterung", out_gdb_name="verstaedterung.gdb",
    target_name="verstaedterung_temp"
):
    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    out_dir = TMP / out_folder
    out_dir.mkdir(parents=True, exist_ok=True)
    gdb_out = out_dir / out_gdb_name
    if not arcpy.Exists(str(gdb_out)):
        arcpy.management.CreateFileGDB(str(out_dir), gdb_out.name)

    target_fc = str(gdb_out / target_name)
    if not arcpy.Exists(target_fc):
        arcpy.management.CopyFeatures(str(stadtbezirke_fc), target_fc)

    def _ensure_area_field(fc):
        names = [f.name for f in arcpy.ListFields(fc)]
        for cand in ("SHAPE_Area", "Shape_Area", "shape_area"):
            if cand in names: return cand
        for n in names:
            if "area" in n.lower(): return n
        tmp = "_AREA_TMP_"
        if tmp not in names:
            arcpy.management.AddField(fc, tmp, "DOUBLE")
            arcpy.management.CalculateGeometryAttributes(fc, [[tmp, "AREA"]], area_unit="SQUARE_METERS")
        return tmp

    # ---- NEU: Feldnamen sicher machen ----
    import re
    def _safe_field(base_prefix, suffix="_area", maxlen=64):
        # nur Buchstaben/Ziffern/Unterstrich
        s = re.sub(r'[^A-Za-z0-9_]', '_', base_prefix)
        # darf nicht mit Ziffer beginnen
        if not re.match(r'[A-Za-z_]', s or ""):
            s = "f_" + s
        # Doppelte Unterstriche zusammenfassen + trimmen
        s = re.sub(r'__+', '_', s).strip('_')
        name = (s + suffix) if s else ("f" + suffix)
        if len(name) > maxlen:
            name = name[:maxlen]
        return name

    def _prefix_from_basename(b):
        b = b.lower()
        for k in ("main_pg_", "main_ln_", "main_pt_"):
            if b.startswith(k):
                b = b[len(k):]
        return b

    # Quellen: GDB(*_diss) + SHP(*_diss.shp)
    sources = {}
    ws_old = arcpy.env.workspace
    try:
        if arcpy.Exists(str(gdb_out)):
            arcpy.env.workspace = str(gdb_out)
            for fc in (arcpy.ListFeatureClasses("*_diss") or []):
                base = fc.replace("_diss", "")
                sources[base] = str(gdb_out / fc)
    finally:
        arcpy.env.workspace = ws_old

    for shp in out_dir.glob("*_diss.shp"):
        base = shp.stem.replace("_diss", "")
        sources.setdefault(base, str(shp))

    if not sources:
        print("⚠️ Keine *_diss-Quellen gefunden.")
        return target_fc, []

    added_fields = []
    existing = {f.name.lower() for f in arcpy.ListFields(target_fc)}

    for base, src in sources.items():
        area_field = _ensure_area_field(src)

        # Präfix aus Basisnamen + sanitizen
        prefix = _prefix_from_basename(base)
        new_field = _safe_field(prefix, "_area", 64)  # GDB: 64 Zeichen

        if new_field.lower() not in existing:
            arcpy.management.AddField(target_fc, new_field, "DOUBLE")
            existing.add(new_field.lower())
            added_fields.append(new_field)

        # Werte je Bezirk SUMMIEREN (falls mehrere Segmente je Bezirk existieren)
        sum_map = {}
        with arcpy.da.SearchCursor(src, [sbzname, sbznr, area_field]) as cur:
            for name, nr, a in cur:
                key = (name, nr)
                sum_map[key] = sum_map.get(key, 0.0) + (float(a) if a is not None else 0.0)

        updated = 0
        with arcpy.da.UpdateCursor(target_fc, [sbzname, sbznr, new_field]) as ucur:
            for name, nr, _ in ucur:
                val = sum_map.get((name, nr))
                if val is not None:
                    ucur.updateRow([name, nr, val])
                    updated += 1

        print(f"• Übernommen: {os.path.basename(src)} → Feld {new_field} ({updated} Treffer)")

    print(f"✅ Attach fertig: {target_fc}")
    return target_fc, added_fields


target_fc, felder = verstaedterung_schritt3_attach_area(TMP=TMP, stadtbezirke_fc=stadtbezirke, sbzname=sbzname, sbznr=sbznr)
print("Ziel:", target_fc)
print("Neu:", felder)


def verstaedterung_schritt4_berechne_flaechen(
    TMP,
    target_fc=None,                                   # optional: FC-Pfad; sonst Standard in GDB
    ew_field_candidates=("EW","EWZ","EINWOHNER","BEV","POP","BEV_GES","EINW"),
    out_folder="verstaedterung",
    out_gdb_name="verstaedterung.gdb",
    total_pct_field="f_inan_pro",                     # Summe aller *_area / Shape_Area * 100
    inten_field="f_inten_m2"                          # Summe aller *_area / Einwohner
):
    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    # Ziel-Featureclass bestimmen (Standard aus Schritt 3)
    if not target_fc:
        target_fc = str((TMP / out_folder / out_gdb_name) / "verstaedterung_temp")
    if not arcpy.Exists(target_fc):
        raise RuntimeError(f"Ziel-FC nicht gefunden: {target_fc}")

    # Felderliste
    fields = [f.name for f in arcpy.ListFields(target_fc)]

    # Shape_Area sicherstellen (m²)
    shape_area = "Shape_Area" if "Shape_Area" in fields else ("SHAPE_Area" if "SHAPE_Area" in fields else None)
    if not shape_area:
        arcpy.management.AddField(target_fc, "Shape_Area", "DOUBLE")
        arcpy.management.CalculateGeometryAttributes(target_fc, [["Shape_Area","AREA"]], area_unit="SQUARE_METERS")
        shape_area = "Shape_Area"
        fields.append(shape_area)

    # Einwohnerfeld ermitteln
    ew_field = next((n for n in fields if n.upper() in [c.upper() for c in ew_field_candidates]), None)
    if not ew_field:
        raise RuntimeError("Kein Einwohnerfeld gefunden (z. B. EW/EINWOHNER/BEV).")

    # *_area-Felder (alle außer Shape_Area selbst)
    area_fields = [n for n in fields if n.lower().endswith("_area") and n.lower() != shape_area.lower()]
    if not area_fields:
        raise RuntimeError("Keine *_area-Felder im Ziel-FC gefunden.")

    # Zuzuordnende *_pro-Felder anlegen
    pro_fields = []
    for a in area_fields:
        p = a[:-5] + "_pro"  # _area → _pro
        if p not in fields:
            arcpy.management.AddField(target_fc, p, "DOUBLE")
            fields.append(p)
        pro_fields.append(p)

    # Gesamtfelder anlegen
    for f in (total_pct_field, inten_field):
        if f not in fields:
            arcpy.management.AddField(target_fc, f, "DOUBLE")
            fields.append(f)

    # Aktualisierung
    with arcpy.da.UpdateCursor(
        target_fc,
        [shape_area, ew_field] + area_fields + pro_fields + [total_pct_field, inten_field]
    ) as cur:
        n_area = len(area_fields)
        for row in cur:
            sa = float(row[0] or 0.0)
            ew = float(row[1] or 0.0)
            total = 0.0

            # pro-Felder (%) mit 2 NK
            for i in range(n_area):
                val = float(row[2 + i] or 0.0)
                total += val
                row[2 + n_area + i] = round((val / sa * 100.0) if sa > 0 else 0.0, 2)

            # Gesamt-Percent & Intensität
            row[-2] = round((total / sa * 100.0) if sa > 0 else 0.0, 2)   # f_inan_pro
            row[-1] = round((total / ew) if ew > 0 else 0.0, 2)           # f_inten_m2

            cur.updateRow(row)

    print(f"✅ Flächenberechnung abgeschlossen: {target_fc}")
    return target_fc, {"area_fields": area_fields, "pro_fields": pro_fields,
                       "total_pct_field": total_pct_field, "inten_field": inten_field}


fc_done, info = verstaedterung_schritt4_berechne_flaechen(TMP=TMP)
print(fc_done, info)


def verstaedterung_schritt5_append_gesamt(
    TMP, stadt, sbzname, sbznr,
    target_fc=None,                             # Standard: .../verstaedterung.gdb/verstaedterung_temp
    out_folder="verstaedterung", out_gdb_name="verstaedterung.gdb",
    ew_field_candidates=("EW","EWZ","EINWOHNER","BEV","POP","BEV_GES","EINW")
):
    import arcpy, os
    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    # kleine Helfer: Feld im FC robust finden
    def _find_field_obj(fc, prefer_name):
        flist = list(arcpy.ListFields(fc))
        # exakt
        for f in flist:
            if f.name == prefer_name:
                return f
        # case-insensitive
        for f in flist:
            if f.name.lower() == prefer_name.lower():
                return f
        # Varianten wie Name_1, SBZ_1
        for f in flist:
            if f.name.lower().startswith(prefer_name.lower()+"_"):
                return f
        return None

    # Ziel-FC bestimmen
    if not target_fc:
        target_fc = str((TMP / out_folder / out_gdb_name) / "verstaedterung_temp")
    if not arcpy.Exists(target_fc):
        raise RuntimeError(f"Ziel-FC nicht gefunden: {target_fc}")

    # Feldliste
    fields = [f.name for f in arcpy.ListFields(target_fc)]

    # Shape_Area sicherstellen
    shape_area = "Shape_Area" if "Shape_Area" in fields else ("SHAPE_Area" if "SHAPE_Area" in fields else None)
    if not shape_area:
        arcpy.management.AddField(target_fc, "Shape_Area", "DOUBLE")
        arcpy.management.CalculateGeometryAttributes(target_fc, [["Shape_Area","AREA"]], area_unit="SQUARE_METERS")
        shape_area = "Shape_Area"; fields.append(shape_area)

    # Einwohnerfeld finden
    ew_field = next((n for n in fields if n.upper() in [c.upper() for c in ew_field_candidates]), None)
    if not ew_field:
        raise RuntimeError("Kein Einwohnerfeld gefunden (z. B. EW/EINWOHNER/BEV/POP).")

    # *_area-Felder (alle außer Shape_Area)
    area_fields = [n for n in fields if n.lower().endswith("_area") and n.lower() != shape_area.lower()]
    if not area_fields:
        raise RuntimeError("Keine *_area-Felder gefunden.")

    # korrespondierende *_pro-Felder sicherstellen
    pro_fields = []
    for a in area_fields:
        p = a[:-5] + "_pro"
        if p not in fields:
            arcpy.management.AddField(target_fc, p, "DOUBLE")
            fields.append(p)
        pro_fields.append(p)

    # Sicherstellen: f_inan_pro, f_inten_m2
    for f in ("f_inan_pro", "f_inten_m2"):
        if f not in fields:
            arcpy.management.AddField(target_fc, f, "DOUBLE")
            fields.append(f)

    # Summen berechnen
    total_sa, total_ew = 0.0, 0.0
    sums = {a: 0.0 for a in area_fields}
    with arcpy.da.SearchCursor(target_fc, [shape_area, ew_field] + area_fields) as cur:
        for row in cur:
            total_sa += float(row[0] or 0.0)
            total_ew += float(row[1] or 0.0)
            for i, a in enumerate(area_fields, start=2):
                sums[a] += float(row[i] or 0.0)

    total_area_sum = sum(sums.values())
    pro_vals = [round((sums[a] / total_sa * 100.0) if total_sa > 0 else 0.0, 2) for a in area_fields]
    f_inan_pro = round((total_area_sum / total_sa * 100.0) if total_sa > 0 else 0.0, 2)
    f_inten_m2 = round((total_area_sum / total_ew) if total_ew > 0 else 0.0, 2)

    # Geometrie zusammenfassen
    gdb_out = (TMP / out_folder / out_gdb_name)
    tmp_diss = str(gdb_out / "_tmp_gesamt_geom")
    if arcpy.Exists(tmp_diss): arcpy.management.Delete(tmp_diss)
    arcpy.management.Dissolve(target_fc, tmp_diss)
    geom = next(arcpy.da.SearchCursor(tmp_diss, ["SHAPE@"]))[0]
    arcpy.management.Delete(tmp_diss)

    # Insert: <stadt> gesamt / "GES"
    insert_fields = ["SHAPE@", sbzname, sbznr, ew_field, shape_area] \
                    + area_fields + pro_fields + ["f_inan_pro", "f_inten_m2"]
    insert_values = [geom, f"{stadt} gesamt", "GES", total_ew, total_sa] \
                    + [sums[a] for a in area_fields] + pro_vals + [f_inan_pro, f_inten_m2]

    with arcpy.da.InsertCursor(target_fc, insert_fields) as icur:
        # --- SBZ anpassen ---
        sbz_index = insert_fields.index(sbznr)
        sbz_field_obj = _find_field_obj(target_fc, sbznr)
        if sbz_field_obj:
            if sbz_field_obj.type == "String":
                insert_values[sbz_index] = ("GES")[:sbz_field_obj.length]
            else:
                insert_values[sbz_index] = -1  # numerischer Sonderwert
        else:
            print(f"⚠️ Hinweis: Feld '{sbznr}' im Ziel-FC nicht gefunden – SBZ wird unverändert eingefügt.")

        # --- Name ggf. kürzen ---
        name_index = insert_fields.index(sbzname)
        name_field_obj = _find_field_obj(target_fc, sbzname)
        if name_field_obj and name_field_obj.type == "String":
            insert_values[name_index] = str(insert_values[name_index])[:name_field_obj.length]
        elif not name_field_obj:
            print(f"⚠️ Hinweis: Feld '{sbzname}' im Ziel-FC nicht gefunden – Name wird unverändert eingefügt.")

        icur.insertRow(insert_values)

    print(f"✅ Gesamtzeile angehängt: {stadt} (EW={int(total_ew)}, Fläche={total_sa:,.0f} m²)")
    return target_fc




verstaedterung_schritt5_append_gesamt(TMP=TMP, stadt=stadt, sbzname=sbzname, sbznr=sbznr)


def verstaedterung_schritt6_export_csv(
    TMP, OUT, sbzname, sbznr,
    src_fc=None,
    out_folder="verstaedterung_ergebnisse",
    out_name="verstaedterung_out.csv"
):
    import arcpy, csv
    from pathlib import Path

    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    TMP = Path(TMP)
    OUT = Path(OUT)

    # Standardquelle (FC in der GDB)
    if not src_fc:
        shp_path = TMP / "verstaedterung" / "verstaedterung_temp.shp"
        gdb_path = TMP / "verstaedterung" / "verstaedterung.gdb" / "verstaedterung_temp"
        src_fc = str(gdb_path if arcpy.Exists(str(gdb_path)) else shp_path)

    if not arcpy.Exists(src_fc):
        raise RuntimeError(f"Quelle nicht gefunden: {src_fc}")

    # --- Zielverzeichnis ---
    out_dir = OUT / out_folder
    out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = out_dir / out_name

    # --- Felder bestimmen ---
    all_fields = [f.name for f in arcpy.ListFields(src_fc)]
    base_fields = [sbzname, sbznr]
    summary_fields = ["f_inan_pro", "f_inten_m2"]

    # Nur vorhandene Felder übernehmen (robust bei Varianten)
    keep_fields = [f for f in base_fields + summary_fields if f in all_fields]
    keep_fields += [f for f in all_fields if f.lower().endswith("_pro")]

    # Duplikate entfernen, Reihenfolge beibehalten
    seen = set()
    keep_fields = [f for f in keep_fields if not (f in seen or seen.add(f))]

    # --- CSV schreiben ---
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(keep_fields)

        with arcpy.da.SearchCursor(src_fc, keep_fields) as cur:
            for row in cur:
                writer.writerow(row)

    print(f"✅ CSV exportiert: {out_csv}")
    print(f"   Spalten: {', '.join(keep_fields)}")
    return str(out_csv)


csv_out = verstaedterung_schritt6_export_csv(
    TMP=TMP,
    OUT=OUT,
    sbzname=sbzname,
    sbznr=sbznr
)
print("Ergebnis:", csv_out)


# -*- coding: utf-8 -*-
import os, io, json, base64, csv, re
import arcpy

# Erwartet in deiner Umgebung bereits gesetzt:
# BASE, INP, TMP, OUT (pathlib.Path oder str)
# stadtbezirke (Pfad), sbzname (Feld), sbznr (Feld), stadt (String)
# CRS, arcpy.env.workspace, arcpy.env.outputCoordinateSystem

arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

# =================== Einstellungen / Pfade ===================
CITY = stadt

GDB_VER = str(TMP / r"Verstaedterung/verstaedterung.gdb")
if not arcpy.Exists(GDB_VER):
    GDB_VER = str(TMP / r"Verstädterung/verstaedterung.gdb")
if not arcpy.Exists(GDB_VER):
    GDB_VER = str(OUT / r"verstaedterung.gdb")  # Fallback

FC_DISTRICTS_SRC = str(stadtbezirke)
CSV_PATH         = str(OUT / r"verstaedterung_ergebnisse/verstaedterung_out.csv")

OUT_DIR = OUT / "verstaedterung_ergebnisse"
TMP_DIR = OUT_DIR / "_tmp"
OUT_DIR.mkdir(parents=True, exist_ok=True)
TMP_DIR.mkdir(parents=True, exist_ok=True)

GJ_DIST  = str(OUT_DIR / "bezirke_verstaedterung.geojson")
GJ_FIA   = str(OUT_DIR / "flaecheninanspruchnahme_dissolved.geojson")
HTML_OUT = str(OUT_DIR / "verstaedterung_interaktiv.html")

# =================== Helper ===================
def to_float_de(x):
    if x is None:
        return 0.0
    s = str(x).strip().replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except:
        return 0.0

def fmt_dec(x, nd=2):
    try:
        return f"{float(x):.{nd}f}".replace(".", ",")
    except:
        return "0,00"

def project_to_wgs84(fc_in, fc_out):
    sr_wgs84 = arcpy.SpatialReference(4326)
    return arcpy.management.Project(fc_in, fc_out, sr_wgs84)

def fc_to_geojson(fc_in, gj_out):
    arcpy.conversion.FeaturesToJSON(fc_in, gj_out, geoJSON="GEOJSON")
    return gj_out

def bounds_from_geojson(gj):
    xs, ys = [], []
    for f in gj.get("features", []):
        g = f.get("geometry", {}) or {}
        t = g.get("type")
        if t == "Polygon":
            for x, y in (g.get("coordinates", [[]])[0] or []):
                xs.append(x); ys.append(y)
        elif t == "MultiPolygon":
            for poly in g.get("coordinates", []):
                for x, y in (poly[0] if poly else []):
                    xs.append(x); ys.append(y)
    if not xs or not ys:
        return None
    return [[min(ys), min(xs)], [max(ys), max(xs)]]

# ====== Kategorien (Wohnnutzung GELB) ======
CATS = {
    "woh":   ("Wohnnutzung",              "#FACC15"),   # gelb
    "strass":("Straßen/Verkehr",          "#111827"),
    "bahn":  ("Bahnverkehr",              "#374151"),
    "flug":  ("Flugverkehr",              "#9CA3AF"),
    "indust":("Industrie/Verarb.",        "#F59E0B"),
    "lager": ("Lagerung/Logistik",        "#D97706"),
    "versorg":("Versorgung/Entsorgung",   "#B45309"),
    "kultur":("Kultur/Unterhaltung",      "#3B82F6"),
    "sport": ("Sportanlagen",             "#10B981"),
    "freizeit":("Freizeitanlagen",        "#34D399"),
    "naherhol":("Freiluft/Naherholung",   "#22C55E"),
    "oeff":  ("Öffentliche Einrichtungen","#6366F1"),
    "bestatt":("Bestattungen",            "#A78BFA"),
    "schiffs":("Schiffsverkehr",          "#60A5FA"),
    "aquakul":("Aquakultur/Fischerei",    "#93C5FD"),
}

def field_to_cat(colname):
    ln = str(colname).lower()
    for key in CATS:
        if key in ln:
            return key
    return None

def make_pie_image(items, size_px=80):
    """
    items: Liste aus (anteil_normiert_0..1, label, color)
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    vals = [v for v, _, _ in items if v > 0]
    cols = [c for _, _, c in items]

    fig = plt.figure(figsize=(size_px/96, size_px/96), dpi=96)
    ax = fig.add_axes([0, 0, 1, 1]); ax.axis("off")
    if vals:
        ax.pie(
            vals,
            colors=cols,
            startangle=90,
            counterclock=False,
            wedgeprops=dict(edgecolor="white", linewidth=0.5, alpha=0.95),
        )
    else:
        circ = plt.Circle((0.5, 0.5), 0.45, color="#D1D5DB", alpha=0.8)
        ax.add_artist(circ)

    buf = io.BytesIO()
    plt.savefig(buf, format="png", dpi=96, transparent=True)
    plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

def polygon_centroid(geom):
    def ring_centroid(coords):
        area2 = cx = cy = 0.0
        pts = coords[:]
        if pts and pts[0] != pts[-1]:
            pts.append(pts[0])
        for i in range(len(pts)-1):
            x1, y1 = pts[i]; x2, y2 = pts[i+1]
            cross = x1*y2 - x2*y1
            area2 += cross
            cx += (x1 + x2) * cross
            cy += (y1 + y2) * cross
        if abs(area2) < 1e-12:
            xs = [p[0] for p in coords]; ys = [p[1] for p in coords]
            return (sum(xs)/len(xs), sum(ys)/len(ys))
        area = area2 / 2.0
        return (cx/(6*area), cy/(6*area))

    t = geom.get("type")
    if t == "Polygon":
        return ring_centroid(geom["coordinates"][0][:])
    if t == "MultiPolygon":
        cxs, cys, As = [], [], []
        for poly in geom["coordinates"]:
            cx, cy = ring_centroid(poly[0][:])
            area2 = 0.0; pts = poly[0][:]
            if pts and pts[0] != pts[-1]:
                pts.append(pts[0])
            for i in range(len(pts)-1):
                x1, y1 = pts[i]; x2, y2 = pts[i+1]
                area2 += x1*y2 - x2*y1
            A = abs(area2)/2.0
            cxs.append(cx); cys.append(cy); As.append(max(A, 1e-6))
        A_sum = sum(As)
        return (sum(cx*a for cx,a in zip(cxs,As))/A_sum,
                sum(cy*a for cy,a in zip(cys,As))/A_sum)
    coords = geom.get("coordinates", [])
    if isinstance(coords, list) and coords and isinstance(coords[0], (int,float)):
        return tuple(coords[:2])
    return (0.0, 0.0)

def build_category_items(props, pro_cols):
    """Nur bekannte Kategorien (CATS) aufsummieren und auf 1.0 normieren."""
    sums = {}
    for col in pro_cols:
        key = field_to_cat(col)
        if key and key in CATS:
            sums[key] = sums.get(key, 0.0) + to_float_de(props.get(col))
    total = sum(v for v in sums.values() if v > 0)
    items = []
    if total > 0:
        for key, val in sums.items():
            if val > 0:
                label, color = CATS[key]
                items.append((val / total, label, color))
    return items, sums, total

def hex_to_rgba(hex_color, alpha=0.35):
    """'#RRGGBB' -> 'rgba(r,g,b,alpha)' für pastellige Tabellenzeilen."""
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return f"rgba(0,0,0,{alpha})"
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"

# =================== 1) Bezirke -> GeoJSON ===================
if not arcpy.Exists(FC_DISTRICTS_SRC):
    raise RuntimeError(f"Stadtbezirke nicht gefunden: {FC_DISTRICTS_SRC}")

fc_wgs = "in_memory/bez_wgs84"
if arcpy.Exists(fc_wgs):
    arcpy.management.Delete(fc_wgs)
project_to_wgs84(FC_DISTRICTS_SRC, fc_wgs)
fc_to_geojson(fc_wgs, GJ_DIST)

with open(GJ_DIST, "r", encoding="utf-8") as f:
    gj_dist = json.load(f)

def _is_total(props):
    name_val = str(props.get(sbzname) or props.get("Name") or props.get("name") or "").strip().lower()
    total_label = f"{stadt}".strip().lower() + " gesamt"
    num_val  = str(props.get(sbznr) or "").strip()
    return (name_val == total_label) or (num_val != "" and not str(num_val).isdigit())

gj_dist["features"] = [ft for ft in gj_dist.get("features", []) if not _is_total(ft.get("properties", {}))]
with open(GJ_DIST, "w", encoding="utf-8") as f:
    json.dump(gj_dist, f, ensure_ascii=False)

# =================== 2) CSV laden & anreichern ===================
if not os.path.exists(CSV_PATH):
    raise RuntimeError(f"CSV nicht gefunden: {CSV_PATH}")

rows_by_sbz = {}
with open(CSV_PATH, "r", encoding="utf-8") as f:
    sample = f.read(4096); f.seek(0)
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,")
    except Exception:
        class D: delimiter = ";"
        dialect = D()
    reader = csv.DictReader(f, dialect=dialect)
    csv_cols = [c.strip() for c in reader.fieldnames]

    def _match_key(row):
        for k in row.keys():
            if k.strip().lower() == str(sbznr).strip().lower():
                return k
        for k in ("SBZ","sbz","S_BZ","sbznr","SBZNR"):
            if k in row:
                return k
        return None

    for r in reader:
        key = _match_key(r)
        if key is None:
            continue
        sbz_val = r.get(key)
        if sbz_val is None:
            continue
        rows_by_sbz[str(sbz_val).strip()] = {k.strip(): v for k, v in r.items()}

pro_cols = [c for c in csv_cols if c.lower().endswith("_pro")]

for ft in gj_dist.get("features", []):
    p = ft.setdefault("properties", {})
    sbz_val = str(p.get(sbznr) or "").strip()
    if sbz_val in rows_by_sbz:
        row = rows_by_sbz[sbz_val]
        for k, v in row.items():
            if k.strip().lower().endswith("_pro") or k.strip().lower() in ("f_inten_m2","f_inan_pro"):
                p[k] = to_float_de(v)
            else:
                p[k] = v

# =================== 3) *_diss mergen (optional) ===================
cands = []
if arcpy.Exists(GDB_VER):
    arcpy.env.workspace = GDB_VER
    for fc in (arcpy.ListFeatureClasses() or []):
        if re.match(r".*_diss$", os.path.basename(fc), flags=re.IGNORECASE):
            try:
                shp = (arcpy.Describe(fc).shapeType or "").lower()
            except Exception:
                shp = ""
            if shp in ("polygon","multipatch"):
                cands.append(os.path.join(GDB_VER, fc))

if not cands:
    GJ_FIA = None
else:
    merged_gdb    = str(TMP_DIR / "fia_merged.gdb")
    if not arcpy.Exists(merged_gdb):
        arcpy.management.CreateFileGDB(str(TMP_DIR), "fia_merged.gdb")
    merged_fc     = os.path.join(merged_gdb, "all_diss_merged")
    dissolved_fc  = os.path.join(merged_gdb, "all_diss_dissolved")
    for kill in (merged_fc, dissolved_fc):
        if arcpy.Exists(kill):
            arcpy.management.Delete(kill)
    arcpy.management.Merge(cands, merged_fc)
    arcpy.management.Dissolve(merged_fc, dissolved_fc)
    fia_wgs = "in_memory/fia_wgs84"
    if arcpy.Exists(fia_wgs):
        arcpy.management.Delete(fia_wgs)
    project_to_wgs84(dissolved_fc, fia_wgs)
    fc_to_geojson(fia_wgs, GJ_FIA)

# =================== 4) Karte ===================
try:
    import folium
    from folium.features import DivIcon
except ImportError:
    raise RuntimeError("Bitte installieren: conda install -c conda-forge folium")

# Basiskarte ohne Eintrag im LayerControl
m = folium.Map(location=[51.0, 9.0], zoom_start=7, tiles=None, zoom_control=True)
folium.TileLayer("cartodbpositron", name=None, control=False).add_to(m)

b = bounds_from_geojson(gj_dist)
if b:
    m.fit_bounds(b, padding=(20, 20))

# Panes & CSS  (Bezirke ganz oben)
try:
    # SuV ganz unten, Torten darüber, Bezirke als oberstes Overlay
    folium.map.CustomPane("svf", z_index=300).add_to(m)
    folium.map.CustomPane("pies", z_index=500).add_to(m)
    folium.map.CustomPane("districts_top", z_index=600).add_to(m)

    m.get_root().html.add_child(folium.Element("""
      <style>
        .leaflet-svf-pane *  { pointer-events: none !important; }
        .leaflet-pies-pane * { pointer-events: none !important; }
        .leaflet-popup-pane  { z-index: 10000 !important; }

        .vz-popup table{border-collapse:collapse;width:100%;}
        .vz-popup th,.vz-popup td{padding:4px 8px;border-bottom:1px solid #e5e7eb;}
        .vz-popup tr:nth-child(even){background:#f9fafb;}
        .vz-popup .kpi{margin:2px 0;}

        /* Gut lesbarer Tooltip für Bezirksnamen */
        .bezirk-tooltip,
        .leaflet-tooltip.bezirk-tooltip {
          background-color: #ffffff !important;
          border: 1px solid #111827 !important;
          color: #111827 !important;
          font-family: system-ui, "Segoe UI", Arial, sans-serif;
          font-size: 12px;
          font-weight: 600;
          padding: 3px 7px;
          border-radius: 4px;
          box-shadow: 0 1px 3px rgba(0,0,0,0.35);
          opacity: 1 !important;
        }
        .bezirk-tooltip.leaflet-tooltip-left:before,
        .bezirk-tooltip.leaflet-tooltip-right:before {
          border: none !important;
        }
      </style>
    """))
except Exception:
    pass

# Overlay: Siedlungs- und Verkehrsfläche
if GJ_FIA and os.path.exists(GJ_FIA):
    with open(GJ_FIA, "r", encoding="utf-8") as f:
        gj_fia = json.load(f)
    def style_fia(_f):
        return {"color": "#666666", "weight": 0.8, "fillColor": "#9CA3AF", "fillOpacity": 0.40}
    folium.GeoJson(
        gj_fia,
        name="Siedlungs- und Verkehrsfläche",
        style_function=style_fia,
        pane="svf",
        **{"interactive": False}
    ).add_to(m)

# Bezirke – Umriss + Popup
CLR_BEZ = "#111111"
def style_bez(_f):
    return {"color": CLR_BEZ, "weight": 2.0, "opacity": 1.0, "fillOpacity": 0.0}
def highlight_bez(_f):
    return {"color": "#2563EB", "weight": 3.2, "opacity": 1.0, "fillOpacity": 0.0}

def label_for_col(col):
    key = field_to_cat(col) or "_other"
    return CATS[key][0] if key in CATS else col

fg_bezirke = folium.FeatureGroup(name="Stadtbezirke (Umriss)", show=True, control=False)

for feat in gj_dist["features"]:
    p = feat.get("properties", {})
    bez = p.get(sbzname, p.get("Name", "(Bezirk)"))

    # Kategorien + Werte vorbereiten
    items, sums, total_suv = build_category_items(p, pro_cols)

    # KPI-Text oben
    kpi_html = f"""
      <div class="kpi">Flächeninanspruchnahme gesamt (SuV / Fläche Stadtbezirk):
        <b>{fmt_dec(p.get('f_inan_pro',0),2)} %</b></div>
      <div class="kpi">Flächennutzungsintensität (SuV pro EW):
        <b>{fmt_dec(p.get('f_inten_m2',0),2)} m²/EW</b></div>
      <div style="margin:4px 0 2px 0;font-size:11px;color:#4b5563;">
        * Info: DE-Schnitt Flächennutzungsintensität in nicht ländlicher Umgebung 2023:
        ca. 295,5 m²/EW
      </div>
    """

    # Tabellenzeilen – gleiche Reihenfolge wie Legende, mit farbigem Hintergrund
    rows = []
    for key, (label, col) in CATS.items():
        val_total = sums.get(key, 0.0)          # Anteil an Gesamtfläche (Prozentpunkte)
        val_suv   = 0.0
        if total_suv > 0.0:
            val_suv = (val_total / total_suv) * 100.0   # Anteil an SuV-Fläche in %
        bg = hex_to_rgba(col, 0.35)
        rows.append(f"""
          <tr style="background:{bg};">
            <td style="padding:4px 8px;">{label}</td>
            <td style="padding:4px 8px;text-align:right;white-space:nowrap;">
              {fmt_dec(val_total,2)} %
            </td>
            <td style="padding:4px 8px;text-align:right;white-space:nowrap;">
              {fmt_dec(val_suv,2)} %
            </td>
          </tr>
        """)

    popup_html = f"""
    <div class="vz-popup" style="font-family:system-ui,'Segoe UI',Arial;font-size:13px;line-height:1.35;min-width:360px;">
      <div style="font-weight:700;margin-bottom:6px;">{bez}</div>
      {kpi_html}
      <div style="font-weight:600;margin:8px 0 4px 0;">Aufschlüsselung nach Nutzungsarten (%)</div>
      <table>
        <thead>
          <tr>
            <th style="text-align:left;width:55%;">Kategorie</th>
            <th style="text-align:right;width:22%;">Anteil an Gesamtfläche</th>
            <th style="text-align:right;width:23%;">Anteil an SuV-Fläche</th>
          </tr>
        </thead>
        <tbody>
          {''.join(rows)}
        </tbody>
      </table>
    </div>"""

    folium.GeoJson(
        feat,
        style_function=style_bez,
        highlight_function=highlight_bez,
        tooltip=folium.Tooltip(
            f"Bezirk: {bez}",
            sticky=False,
            class_name="bezirk-tooltip"
        ),
        popup=folium.Popup(popup_html, max_width=520),
        pane="districts_top"
    ).add_to(fg_bezirke)

fg_bezirke.add_to(m)

# Torten skalieren (MIN..MAX) anhand f_inan_pro
fin_vals = [to_float_de(ft.get("properties", {}).get("f_inan_pro")) for ft in gj_dist["features"]]
max_finan = max([v for v in fin_vals if v > 0] or [100.0])
MIN_PX, MAX_PX = 10, 60

# Torten-Layer
fg_pies = folium.FeatureGroup(name="Nutzungsanteile (Tortendiagramm)", show=False)

for feat in gj_dist["features"]:
    p = feat.get("properties", {}); geom = feat.get("geometry", {})

    items, sums_dummy, total_dummy = build_category_items(p, pro_cols)

    if not items:
        size_px = MIN_PX
        img = make_pie_image([], size_px=size_px)
    else:
        fin = to_float_de(p.get("f_inan_pro"))
        scale = 0.0 if max_finan <= 0 else min(max(fin / max_finan, 0.0), 1.0)
        size_px = int(MIN_PX + (MAX_PX - MIN_PX) * scale)
        img = make_pie_image(items, size_px=size_px)

    cx, cy = polygon_centroid(geom)
    html = f'<img src="{img}" style="width:{size_px}px;height:{size_px}px;">'
    icon = DivIcon(
        icon_size=(size_px, size_px),
        icon_anchor=(size_px // 2, size_px // 2),
        html=html
    )
    bez_name = p.get(sbzname, p.get("Name", "(Bezirk)"))
    folium.Marker(
        location=[cy, cx],
        icon=icon,
        tooltip=f"{bez_name} – Tortendiagramm",
        pane="pies"
    ).add_to(fg_pies)

fg_pies.add_to(m)

# Titel & Legende
def add_title(map_obj, text):
    title_html = f"""
    <div style="
        position: fixed; top: 10px; left: 50%; transform: translateX(-50%);
        z-index: 10001; background: rgba(208,208,208,0.95);
        padding: 8px 14px; border-radius: 10px; border: 1px solid #ddd;
        box-shadow: 0 1px 4px rgba(0,0,0,0.18);
        font-family: system-ui, Segoe UI, Arial; font-size: 28px; font-weight: 600;">
        Verstädterung – {text}
    </div>"""
    map_obj.get_root().html.add_child(folium.Element(title_html))

def add_legend(map_obj):
    rows = []
    for key, (label, col) in CATS.items():
        rows.append(f"""
          <div style="display:flex;align-items:center;gap:8px;margin:2px 0;">
            <span style="display:inline-block;width:14px;height:14px;background:{col};border:1px solid #222"></span>
            <span>{label}</span>
          </div>""")
    fia_row = ""
    if GJ_FIA and os.path.exists(GJ_FIA):
        fia_row = """
          <div style="display:flex;align-items:center;gap:8px;margin:3px 0;">
            <span style="display:inline-block;width:16px;height:12px;background:#9CA3AF;border:1px solid #666"></span>
            <span>Siedlungs- und Verkehrsfläche</span>
          </div>"""
    html = f"""
    <div style="position: fixed; bottom: 14px; left: 14px; z-index: 999;
                background: rgba(255,255,255,0.97); padding: 10px 12px;
                border: 1px solid #ccc; border-radius: 8px; max-width: 340px;
                box-shadow: 0 1px 4px rgba(0,0,0,0.18);
                font-family: system-ui, 'Segoe UI', Arial; font-size: 12px;">
      <div style="font-weight:600; margin-bottom:6px;">Legende</div>
      <div style="display:flex;align-items:center;gap:8px;margin:3px 0;">
        <span style="display:inline-block;width:20px;height:0;border-top:2px solid #111;"></span>
        <span>Stadtbezirke (Umriss)</span>
      </div>
      {fia_row}
      <div style="font-weight:600;margin-top:6px;">Nutzungsarten (für Tabelle/Torten)</div>
      {''.join(rows)}
    </div>"""
    map_obj.get_root().html.add_child(folium.Element(html))

folium.LayerControl(collapsed=False, position="topright").add_to(m)
add_legend(m)
add_title(m, CITY)

# ---------- JS: Popups sicher mit EINEM Klick öffnen ----------
m.get_root().html.add_child(folium.Element("""
<script>
  (function() {
    function ensureSingleClickPopups() {
      if (typeof window._leaflet_map === "undefined") {
        for (var k in window) {
          if (window[k] && window[k] instanceof L.Map) {
            window._leaflet_map = window[k];
            break;
          }
        }
      }
      var map = window._leaflet_map;
      if (!map) return;
      map.eachLayer(function(layer) {
        if (layer && layer.feature && layer.getPopup && !layer._singleClickBound) {
          layer.on('click', function(e) {
            this.openPopup();
          });
          layer._singleClickBound = true;
        }
      });
    }
    setTimeout(ensureSingleClickPopups, 300);
  })();
</script>
"""))

m.save(HTML_OUT)
print("✅ Interaktive Karte gespeichert:", HTML_OUT)
if GJ_FIA and os.path.exists(GJ_FIA) and cands:
    print("ℹ️  Dissolved-Fläche basiert auf:", ", ".join(os.path.basename(p) for p in cands))

def umwelt_config(
    extra_code_fields=None,
    main_targets=None,
    roads_name="gis_osm_roads_free",
    stadtbezirk_basen=("stadtbezirke",),
):
    # --- Helper: "X Meters" ---
    def meters(value):
        try:
            v = float(value)
            if v.is_integer():
                v = int(v)
            return f"{v} Meters"
        except Exception:
            return str(value)

    # --- Extra-Code-Felder (falls None → Defaults) ---
    EXTRA_CODE_FIELDS = extra_code_fields or {
        "main.ln_lagerung": ["funktion"],                 # 8100 liegt in 'funktion'
        "main.ln_versorgungundentsorgung": ["art"],       # 2610 liegt in 'art'
    }

    # --- Ziel-Layer (falls None → Defaults) ---
    MAIN_TARGETS = main_targets or [
        "main.ln_abbau",
        "main.ln_bahnverkehr",
        "main.ln_flugverkehr",
        "main.ln_freizeitanlage",
        "main.ln_industrieundverarbeitendesgewerbe",
        "main.ln_lagerung",
        "main.ln_sportanlage",
        "main.ln_versorgungundentsorgung",
    ]

    # --- Regeln (Distanzen) ---
    REGELN = {
        "akustisch": {
            "layers": {
                "main.ln_abbau": meters(300),
                "main.ln_bahnverkehr": meters(200),
                "main.ln_flugverkehr": meters(3000),
                "main.ln_freizeitanlage": meters(200),
                "main.ln_industrieundverarbeitendesgewerbe": meters(500),
                "main.ln_lagerung": meters(90),
                "main.ln_sportanlage": meters(200),
                "main.ln_versorgungundentsorgung": meters(90),
            },
            "roads": {
                5111: meters(1800),
                5112: meters(800), 5113: meters(800),
                5114: meters(330),
                5115: meters(210),
                5121: meters(90), 5122: meters(90), 5123: meters(90), 5125: meters(90),
            },
            "exclude_zustand_2100": True,
            "exclude_oberflaeche_2000": False,
            "extras": []
        },
        "visuell": {
            "layers": {
                "main.ln_abbau": meters(300),
                "main.ln_bahnverkehr": meters(500),
                "main.ln_flugverkehr": meters(3000),
                "main.ln_industrieundverarbeitendesgewerbe": meters(500),
                "main.ln_lagerung": meters(300),
                "main.ln_versorgungundentsorgung": meters(300),
            },
            "roads": {
                5111: meters(500),
                5112: meters(500), 5113: meters(500),
                5114: meters(500),
                5115: meters(300),
                5121: meters(300), 5122: meters(300), 5123: meters(300), 5125: meters(300),
            },
            "exclude_zustand_2100": False,
            "exclude_oberflaeche_2000": True,
            "extras": []
        },
        "olfaktorisch": {
            "layers": {
                "main.ln_industrieundverarbeitendesgewerbe": meters(250),
            },
            "roads": {
                5111: meters(250),
                5112: meters(150), 5113: meters(150),
                5114: meters(75),
                5115: meters(50),
                5121: meters(50), 5122: meters(50), 5123: meters(50), 5125: meters(50),
            },
            "exclude_zustand_2100": True,
            "exclude_oberflaeche_2000": False,
            "extras": [
                ("main.ln_lagerung", [8100], meters(500), True,  ["funktion"]),
                ("main.ln_versorgungundentsorgung", [2610], meters(500), False, ["art"]),
            ]
        }
    }

    # Rückgabe (alles zentral an einer Stelle)
    return {
        "EXTRA_CODE_FIELDS": EXTRA_CODE_FIELDS,
        "MAIN_TARGETS": tuple(MAIN_TARGETS),
        "ROADS_NAME": roads_name,
        "STADTBEZIRK_BASEN": tuple(stadtbezirk_basen),
        "REGELN": REGELN,
        "meters": meters,  # falls du die Helper-Funktion extern brauchst
    }


cfg = umwelt_config()
REGELN = cfg["REGELN"]
EXTRA_CODE_FIELDS = cfg["EXTRA_CODE_FIELDS"]
main_targets = cfg["MAIN_TARGETS"]
roads_name = cfg["ROADS_NAME"]


def umwelt_schritt1_baue_umweltbelastung(
    TMP,
    stadt,
    REGELN,
    roads_name,
    extra_code_fields=None,
    out_folder="umweltbelastung",
    out_gdb_name="umweltbelastung.gdb"
):
    import re, os
    from pathlib import Path
    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    TMP = Path(TMP)
    daten_dir = TMP / f"daten_{stadt}"
    CUT_GDB   = daten_dir / "cut.gdb"
    UML_DIR   = TMP / out_folder
    UML_GDB   = UML_DIR / out_gdb_name

    # ---------- Helfer ----------
    def _safe_name(s):                     # gdb-kompatibel
        return re.sub(r"[^A-Za-z0-9_]", "_", str(s).replace(".", "_"))

    def _fields_lc(fc):
        return {f.name.lower(): (f.name, f.type) for f in arcpy.ListFields(fc)}

    def _get_field(fc, candidates):        # Feld nach Namen/Teilstring
        fldmap = _fields_lc(fc)
        for c in candidates:
            if c.lower() in fldmap: return fldmap[c.lower()]
        for c in candidates:
            for k, v in fldmap.items():
                if c.lower() in k: return v
        return None, None

    def _sql_eq(fc, fld, val, ftype):
        f = arcpy.AddFieldDelimiters(fc, fld)
        return f"{f} = '{val}'" if ftype in ("String","Guid") else f"{f} = {val}"

    def _sql_ne(fc, fld, val, ftype):
        f = arcpy.AddFieldDelimiters(fc, fld)
        return f"{f} <> '{val}'" if ftype in ("String","Guid") else f"{f} <> {val}"

    def _sql_in(fc, fld, vals, ftype):
        f = arcpy.AddFieldDelimiters(fc, fld)
        v = ",".join([f"'{x}'" if ftype in ("String","Guid") else str(x) for x in vals])
        return f"{f} IN ({v})"

    def _norm_dist(d):
        s = str(d).strip()
        return s if s.lower().endswith("meters") else f"{float(s):g} Meters"

    def _resolve_any_fc(basename, allow_nocut=False):
        """
        Sucht Quelle in cut.gdb (*_cut bevorzugt) UND als SHP in daten_{stadt}.
        allow_nocut=True erlaubt auch Dateien ohne '_cut' (für OSM-Roads).
        """
        key = _safe_name(basename).lower()
        cands = []

        # a) GDB durchsuchen
        if arcpy.Exists(str(CUT_GDB)):
            ws_old = arcpy.env.workspace
            try:
                arcpy.env.workspace = str(CUT_GDB)
                for fc in (arcpy.ListFeatureClasses() or []):
                    n = fc.lower()
                    if key in n and ("_cut" in n or allow_nocut):
                        cands.append(os.path.join(str(CUT_GDB), fc))
            finally:
                arcpy.env.workspace = ws_old

        # b) SHP in daten_{stadt}
        for shp in daten_dir.glob("*.shp"):
            n = shp.stem.lower()
            if key in n and ("_cut" in n or allow_nocut):
                cands.append(str(shp))

        if not cands:
            return None

        # Sortierung: *_cut zuerst, dann längster Name
        def _score(p):
            n = os.path.basename(p).lower()
            return (0 if "_cut" in n else 1, -len(n))
        cands.sort(key=_score)
        return cands[0]

    def _resolve_cut_fc(basename):
        """Nur *_cut (für die main-Layer)."""
        p = _resolve_any_fc(basename, allow_nocut=False)
        if not p:
            raise FileNotFoundError(f"Kein *_cut-Layer für {basename} gefunden.")
        return p

    def _buffer_to_gdb(in_fc, where, dist, out_name):
        src = in_fc
        lyr = None
        try:
            if where:
                lyr = arcpy.management.MakeFeatureLayer(in_fc, "lyr_sel")
                arcpy.management.SelectLayerByAttribute(lyr, "NEW_SELECTION", where)
                src = lyr
            UML_DIR.mkdir(parents=True, exist_ok=True)
            if not arcpy.Exists(str(UML_GDB)):
                arcpy.management.CreateFileGDB(str(UML_DIR), UML_GDB.name)
            out_fc = os.path.join(str(UML_GDB), _safe_name(out_name))
            if arcpy.Exists(out_fc): arcpy.management.Delete(out_fc)
            arcpy.analysis.Buffer(src, out_fc, _norm_dist(dist), dissolve_option="ALL")
            print("✅", out_fc)
            return out_fc
        finally:
            if lyr: arcpy.management.Delete(lyr)

    # Feldkandidaten
    F_ZUSTAND = ["zustand"]
    F_OBERF   = ["oberflaeche","oberfläche","oberfl","oberfl_art","surface","belag"]
    F_CODE    = ["code","klasse","klassifizierung","roadcode","typ","key","objart","objektart","fclass"]

    extra_code_fields = extra_code_fields or {}

    UML_DIR.mkdir(parents=True, exist_ok=True)
    if not arcpy.Exists(str(UML_GDB)):
        arcpy.management.CreateFileGDB(str(UML_DIR), UML_GDB.name)

    created   = {k: [] for k in REGELN.keys()}
    summaries = {}

    # ---------- Kategorien abarbeiten ----------
    for kat, reg in REGELN.items():
        # 1) Haupt-Layer (nur *_cut)
        for layer_name, dist in reg.get("layers", {}).items():
            fc = _resolve_any_fc(layer_name, allow_nocut=False)
            if not fc:
                print(f"⚠️ fehlt: {layer_name}_cut")
                continue

            fld_z, t_z = _get_field(fc, F_ZUSTAND)
            fld_o, t_o = _get_field(fc, F_OBERF)

            where_parts = []
            if reg.get("exclude_zustand_2100") and fld_z:
                where_parts.append(_sql_ne(fc, fld_z, 2100, t_z))
            if reg.get("exclude_oberflaeche_2000") and fld_o:
                where_parts.append(_sql_ne(fc, fld_o, 2000, t_o))
            where = " AND ".join(where_parts) if where_parts else None

            out = _buffer_to_gdb(fc, where, dist, f"{kat}_{_safe_name(layer_name)}_buf")
            if out: created[kat].append(out)

        # 2) Straßen (dürfen auch ohne _cut als SHP vorliegen)
        roads_fc = _resolve_any_fc(roads_name, allow_nocut=True)
        if not roads_fc:
            print(f"⚠️ {roads_name} nicht gefunden (cut.gdb oder SHP in daten_{stadt})")
        else:
            fld_c, t_c = _get_field(roads_fc, F_CODE)
            fld_z, t_z = _get_field(roads_fc, F_ZUSTAND)
            fld_o, t_o = _get_field(roads_fc, F_OBERF)
            if not fld_c:
                print("⚠️ kein Klassenfeld für Straßen gefunden")
            else:
                for code, dist in reg.get("roads", {}).items():
                    where = _sql_eq(roads_fc, fld_c, int(code), t_c)
                    if reg.get("exclude_zustand_2100") and fld_z:
                        where += " AND " + _sql_ne(roads_fc, fld_z, 2100, t_z)
                    if reg.get("exclude_oberflaeche_2000") and fld_o:
                        where += " AND " + _sql_ne(roads_fc, fld_o, 2000, t_o)
                    out = _buffer_to_gdb(roads_fc, where, dist, f"{kat}_roads_{int(code)}_buf")
                    if out: created[kat].append(out)

        # 3) Extras (Codes)
        for extra in reg.get("extras", []):
            if len(extra) == 5:
                layer_name, codes, dist, excl_surface, pref_fields = extra
            else:
                layer_name, codes, dist, excl_surface = extra
                pref_fields = extra_code_fields.get(layer_name, [])
            fc = _resolve_any_fc(layer_name, allow_nocut=False)
            if not fc:
                print(f"⚠️ fehlt: {layer_name}_cut")
                continue

            fld_c, t_c = _get_field(fc, list(pref_fields) + F_CODE)
            fld_z, t_z = _get_field(fc, F_ZUSTAND)
            fld_o, t_o = _get_field(fc, F_OBERF)

            where_parts = []
            if fld_c and codes:
                where_parts.append(_sql_in(fc, fld_c, codes, t_c))
            else:
                print(f"ℹ️ Extra {layer_name}: kein passendes Code-Feld gefunden – puffere Klasse komplett.")
            if reg.get("exclude_zustand_2100") and fld_z:
                where_parts.append(_sql_ne(fc, fld_z, 2100, t_z))
            if excl_surface and fld_o:
                where_parts.append(_sql_ne(fc, fld_o, 2000, t_o))

            where = " AND ".join(where_parts) if where_parts else None
            out = _buffer_to_gdb(fc, where, dist, f"{kat}_{_safe_name(layer_name)}_extra")
            if out: created[kat].append(out)

        # 4) Merge + Dissolve
        if created[kat]:
            merged = os.path.join(str(UML_GDB), f"{kat}_merged")
            gesamt  = os.path.join(str(UML_GDB), f"{kat}_gesamt")
            if arcpy.Exists(merged): arcpy.management.Delete(merged)
            if arcpy.Exists(gesamt): arcpy.management.Delete(gesamt)
            arcpy.management.Merge(created[kat], merged)
            arcpy.management.Dissolve(merged, gesamt, multi_part="SINGLE_PART")
            summaries[kat] = gesamt
            print("✅ Zusammenfassung:", gesamt)
        else:
            print(f"ℹ️ nichts erzeugt für {kat}")

    print(f"🎉 fertig. Ausgabe-GDB: {UML_GDB}")
    return {"gdb": str(UML_GDB), "buffers": created, "summaries": summaries}


res = umwelt_schritt1_baue_umweltbelastung(
    TMP=TMP, stadt=stadt,
    REGELN=REGELN, roads_name=roads_name,
    extra_code_fields=EXTRA_CODE_FIELDS
)


import arcpy, os, csv
from pathlib import Path

def umwelt_schritt4_build_sbz_belastung(
    TMP, OUT, stadt,
    akustisch_fc="akustisch_gesamt",
    visuell_fc="visuell_gesamt",
    olfaktorisch_fc="olfaktorisch_gesamt",
    out_gdb_name="umweltbelastung.gdb",
    out_fc_name="stadtbezirke_belastung"
):
    arcpy.env.overwriteOutput = True
    arcpy.env.addOutputsToMap = False

    TMP = Path(TMP)
    OUT = Path(OUT)
    uml_gdb = TMP / "umweltbelastung" / out_gdb_name

    if not arcpy.Exists(str(uml_gdb)):
        raise RuntimeError(f"GDB fehlt: {uml_gdb}")

    def _fc(name):
        p = os.path.join(str(uml_gdb), name)
        if not arcpy.Exists(p):
            raise RuntimeError(f"Featureclass fehlt: {p}")
        return p

    fc_aku = _fc(akustisch_fc)
    fc_vis = _fc(visuell_fc)
    fc_olf = _fc(olfaktorisch_fc)

    # === Stadtbezirke finden ===
    daten_dir = TMP / f"daten_{stadt}"
    def _pick_bezirke():
        for p in list(daten_dir.glob("stadtbezirke*_cut.shp")) + \
                 list(daten_dir.rglob("*bezirke*_cut.shp")) + \
                 list(daten_dir.rglob("*bezirk*_cut.shp")):
            return str(p)
        shp = (OUT.parent / "input" / "stadtbezirke.shp")  # Fallback
        return str(shp) if shp.exists() else None
    sbz_src = _pick_bezirke()
    if not sbz_src or not arcpy.Exists(sbz_src):
        raise RuntimeError("Stadtbezirke nicht gefunden (erwarte *_cut oder input/stadtbezirke.shp).")

    # === 1) Union der 3 Gesamt-Layer (mit GAPS) ===
    union_fc = os.path.join(str(uml_gdb), "beein_union_raw")
    if arcpy.Exists(union_fc): arcpy.management.Delete(union_fc)
    arcpy.analysis.Union([fc_aku, fc_vis, fc_olf], union_fc, "ALL", None, "GAPS")

    # === 2) overlap_n robust berechnen ===
    def _fid_for(union_fc, input_fc_path):
        base = os.path.basename(input_fc_path).lower()
        flds = [f.name for f in arcpy.ListFields(union_fc)]
        cands = [n for n in flds if n.lower().startswith("fid_") and base in n.lower()]
        if cands:
            return cands[0]
        cands = [n for n in flds if n.lower().startswith("fid_")]
        return sorted(cands, key=len)[0] if cands else None

    fid_aku = _fid_for(union_fc, fc_aku)
    fid_vis = _fid_for(union_fc, fc_vis)
    fid_olf = _fid_for(union_fc, fc_olf)
    for n in (fid_aku, fid_vis, fid_olf):
        if not n:
            raise RuntimeError("FID-Feld im Union nicht gefunden – overlap_n kann nicht berechnet werden.")

    # Felder anlegen
    for nm,ft in [("aku","SHORT"),("vis","SHORT"),("olf","SHORT"),("overlap_n","SHORT")]:
        if nm.lower() not in {f.name.lower() for f in arcpy.ListFields(union_fc)}:
            arcpy.management.AddField(union_fc, nm, ft)

    # Flags setzen
    code_block = """
def flag(v):
    try:
        return 1 if v != -1 else 0
    except:
        return 0
"""
    arcpy.management.CalculateField(union_fc, "aku", f"flag(!{fid_aku}!)", "PYTHON3", code_block)
    arcpy.management.CalculateField(union_fc, "vis", f"flag(!{fid_vis}!)", "PYTHON3", code_block)
    arcpy.management.CalculateField(union_fc, "olf", f"flag(!{fid_olf}!)", "PYTHON3", code_block)
    arcpy.management.CalculateField(union_fc, "overlap_n", "!aku! + !vis! + !olf!", "PYTHON3")

    # === 3) Intersect mit Stadtbezirken (nur overlap >= 1) ===
    sel_union = os.path.join(str(uml_gdb), "beein_union_sel")
    if arcpy.Exists(sel_union): arcpy.management.Delete(sel_union)
    arcpy.analysis.Select(union_fc, sel_union, "overlap_n >= 1")

    inter_fc = os.path.join(str(uml_gdb), "beein_by_bezirk")
    if arcpy.Exists(inter_fc): arcpy.management.Delete(inter_fc)
    arcpy.analysis.Intersect([sel_union, sbz_src], inter_fc, "ALL", None, "INPUT")

    # === 4) Bezirksnamenfeld bestimmen ===
    def _pick_bezirk_field(fc):
        cand = ["SBZNAME","STADTBZNAM","BEZIRK","BEZ_NAME","STADTBEZIRK","NAME","sbzname"]
        names = [f.name for f in arcpy.ListFields(fc)]
        for c in cand:
            if c in names: return c
        for f in arcpy.ListFields(fc):
            if f.type == "String" and any(k in f.name.lower() for k in ["bezirk","stadtbez","name"]):
                return f.name
        for f in arcpy.ListFields(fc):
            if f.type == "String": return f.name
        return "OBJECTID"

    bez_fld_inter = _pick_bezirk_field(inter_fc)

    # === 5) Flächen je Bezirk und Kategorie 1/2/3 aufsummieren ===
    agg = {}
    with arcpy.da.SearchCursor(inter_fc, [bez_fld_inter, "overlap_n", "SHAPE@AREA"]) as cur:
        for bez, n, a in cur:
            if bez is None: bez = "Unbekannt"
            d = agg.setdefault(bez, {"1":0.0,"2":0.0,"3":0.0})
            k = "3" if n == 3 else ("2" if n == 2 else "1")
            d[k] += float(a or 0.0)

    # === 6) Kopie der Stadtbezirke in GDB + Prozentfelder schreiben ===
    out_fc = os.path.join(str(uml_gdb), out_fc_name)
    if arcpy.Exists(out_fc): arcpy.management.Delete(out_fc)
    arcpy.conversion.FeatureClassToFeatureClass(sbz_src, str(uml_gdb), out_fc_name)

    for nm in ("belastung1","belastung2","belastung3"):
        if nm not in [f.name for f in arcpy.ListFields(out_fc)]:
            arcpy.management.AddField(out_fc, nm, "DOUBLE")

    bez_fld_sbz = _pick_bezirk_field(out_fc)

    total = {}
    with arcpy.da.SearchCursor(out_fc, [bez_fld_sbz, "SHAPE@AREA"]) as cur:
        for bez, area in cur:
            total[bez] = float(area or 0.0)

    with arcpy.da.UpdateCursor(out_fc, [bez_fld_sbz, "belastung1","belastung2","belastung3"]) as u:
        for bez, p1, p2, p3 in u:
            tot = total.get(bez, 0.0)
            a = agg.get(bez, {"1":0.0,"2":0.0,"3":0.0})
            if tot > 0:
                v1 = round(a["1"]/tot*100.0, 2)
                v2 = round(a["2"]/tot*100.0, 2)
                v3 = round(a["3"]/tot*100.0, 2)
            else:
                v1 = v2 = v3 = 0.0
            u.updateRow([bez, v1, v2, v3])

    print(f"✅ erstellt: {out_fc}")

    # === 7) CSV-Export: Kopie der Attributtabelle nach output/umweltbelastung_ergebnisse ===
    csv_dir = OUT / "umweltbelastung_ergebnisse"
    csv_dir.mkdir(parents=True, exist_ok=True)
    csv_path = csv_dir / "umweltbelastung_ergebnis.csv"

    # alle Nicht-Geom-Felder
    field_objs = arcpy.ListFields(out_fc)
    fields = [f.name for f in field_objs if f.type not in ("Geometry", "Raster")]

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(fields)
        with arcpy.da.SearchCursor(out_fc, fields) as cur:
            for row in cur:
                writer.writerow(row)

    print(f"📝 CSV exportiert: {csv_path}")

    return out_fc, str(csv_path)


sbz_fc = umwelt_schritt4_build_sbz_belastung(TMP, OUT, stadt="Hannover")
print("Ergebnis-FC:", sbz_fc)


import arcpy, os, json
from pathlib import Path
import folium
from branca.element import Element

arcpy.env.overwriteOutput = True
arcpy.env.addOutputsToMap = False

# ---------------------------------------
# Pfade (TMP, OUT kommen von außen)
# ---------------------------------------
UML_GDB = TMP / "umweltbelastung" / "umweltbelastung.gdb"
OUT_UML = OUT / "umweltbelastung_ergebnisse"
WEB_DIR = OUT_UML / "web"
WEB_DIR.mkdir(parents=True, exist_ok=True)

# --- Quellen aus GDB
SBZ_FC   = str(UML_GDB / "stadtbezirke_belastung")
INTER_FC = str(UML_GDB / "beein_by_bezirk")

AK_FC = str(UML_GDB / "akustisch_gesamt")
VI_FC = str(UML_GDB / "visuell_gesamt")
OL_FC = str(UML_GDB / "olfaktorisch_gesamt")

if not arcpy.Exists(SBZ_FC):
    raise RuntimeError(f"stadtbezirke_belastung fehlt in {UML_GDB}")
if not arcpy.Exists(INTER_FC):
    alt = str(UML_GDB / "beein_union_sel")
    if arcpy.Exists(alt):
        INTER_FC = alt
    else:
        raise RuntimeError("weder 'beein_by_bezirk' noch 'beein_union_sel' gefunden.")
for fc, name in [(AK_FC, "akustisch_gesamt"),
                 (VI_FC, "visuell_gesamt"),
                 (OL_FC, "olfaktorisch_gesamt")]:
    if not arcpy.Exists(fc):
        raise RuntimeError(f"Feature-Class '{name}' fehlt in {UML_GDB}")

# --- GeoJSON-Ziele
SBZ_GJ = str(WEB_DIR / "stadtbezirke_belastung.geojson")
B1_GJ  = str(WEB_DIR / "belastung1.geojson")
B2_GJ  = str(WEB_DIR / "belastung2.geojson")
B3_GJ  = str(WEB_DIR / "belastung3.geojson")

AK_GJ = str(WEB_DIR / "akustisch_gesamt.geojson")
VI_GJ = str(WEB_DIR / "visuell_gesamt.geojson")
OL_GJ = str(WEB_DIR / "olfaktorisch_gesamt.geojson")

def export_geojson(in_fc, where, out_geojson):
    """Exportiert eine FC nach GeoJSON (immer in WGS84)"""
    lyr = "uml_tmp_sel"
    tmp_proj = arcpy.env.scratchGDB + "\\tmp_proj_wgs84"

    if arcpy.Exists(lyr):
        arcpy.management.Delete(lyr)
    if arcpy.Exists(tmp_proj):
        arcpy.management.Delete(tmp_proj)

    arcpy.management.MakeFeatureLayer(in_fc, lyr)
    if where:
        arcpy.management.SelectLayerByAttribute(lyr, "NEW_SELECTION", where)

    WGS84 = arcpy.SpatialReference(4326)
    arcpy.management.Project(lyr, tmp_proj, WGS84)

    arcpy.conversion.FeaturesToJSON(
        in_features=tmp_proj,
        out_json_file=out_geojson,
        format_json="FORMATTED",
        include_z_values="NO_Z_VALUES",
        include_m_values="NO_M_VALUES",
        geoJSON="GEOJSON"
    )

    arcpy.management.Delete(lyr)
    arcpy.management.Delete(tmp_proj)

# --- Export
export_geojson(SBZ_FC, None, SBZ_GJ)

flds = [f.name for f in arcpy.ListFields(INTER_FC)]
overlap_field = next((n for n in flds if n.lower() == "overlap_n"), None)
if not overlap_field:
    raise RuntimeError(f"Feld 'overlap_n' fehlt in {INTER_FC}")

export_geojson(INTER_FC, f"{arcpy.AddFieldDelimiters(INTER_FC, overlap_field)} = 1", B1_GJ)
export_geojson(INTER_FC, f"{arcpy.AddFieldDelimiters(INTER_FC, overlap_field)} = 2", B2_GJ)
export_geojson(INTER_FC, f"{arcpy.AddFieldDelimiters(INTER_FC, overlap_field)} = 3", B3_GJ)

export_geojson(AK_FC, None, AK_GJ)
export_geojson(VI_FC, None, VI_GJ)
export_geojson(OL_FC, None, OL_GJ)

print("GeoJSONs erzeugt:",
      SBZ_GJ, B1_GJ, B2_GJ, B3_GJ, AK_GJ, VI_GJ, OL_GJ,
      sep="\n - ")

# --- Bounds-Helfer
def gj_bounds(gj):
    import math
    minx, miny, maxx, maxy = math.inf, math.inf, -math.inf, -math.inf
    def rec(c):
        nonlocal minx, miny, maxx, maxy
        if isinstance(c[0], (float, int)):
            x, y = c[0], c[1]
            minx, miny = min(minx,x), min(miny,y)
            maxx, maxy = max(maxx,x), max(maxy,y)
        else:
            for cc in c:
                rec(cc)
    def walk(g):
        t = g.get("type")
        if t == "FeatureCollection":
            for f in g["features"]:
                walk(f["geometry"])
        elif t == "Feature":
            walk(g["geometry"])
        else:
            rec(g["coordinates"])
    walk(gj)
    return [[miny, minx], [maxy, maxx]]

# --- Folium-Karte
with open(SBZ_GJ, "r", encoding="utf-8") as f:
    sbz_geo = json.load(f)

m = folium.Map(tiles=None, zoom_start=12, control_scale=True)
folium.TileLayer("cartodbpositron", name="", control=False).add_to(m)
m.fit_bounds(gj_bounds(sbz_geo))

# Pane für Stadtbezirke, aber unterhalb der Popup-Pane
folium.map.CustomPane("districts_top", z_index=400).add_to(m)

# ------------------------------------------------
# Titel
# ------------------------------------------------
title_html = f"""
<div style="position: fixed; top: 10px; left: 50%; transform: translateX(-50%);
            z-index: 9999; background: rgba(242,206,239,0.95); padding: 6px 12px;
            border-radius: 6px; border: 1px solid #ccc;
            font-family: system-ui,'Segoe UI',Arial;
            font-size: 28px; font-weight: 600;">
  Umweltbelastung – {stadt}
</div>
"""
m.get_root().html.add_child(Element(title_html))

# ------------------------------------------------
# Styles
# ------------------------------------------------
CLR_BEZ = "#111111"

def style_bezirke(_f):
    return {"color": CLR_BEZ, "weight": 2.0, "opacity": 1.0, "fillOpacity": 0.0}

def highlight_bezirke(_f):
    return {"color": "#2563EB", "weight": 3.2, "opacity": 1.0, "fillOpacity": 0.0}

def style_cat(col):
    return lambda _f: {
        "fillColor": col,
        "color": col,
        "weight": 0.5,
        "fillOpacity": 0.35,
    }

COL_B1 = "#FFE032"   # einfache Belastung
COL_B2 = "#FF9900"   # doppelte Belastung
COL_B3 = "#E60000"   # dreifache Belastung

COL_OL = "#7FFF00"   # olfaktorisch
COL_VI = "#8B4513"   # visuell
COL_AK = "#1F78B4"   # akustisch

# ------------------------------------------------
# Felder für Name + Belastungen suchen
# ------------------------------------------------
props0 = sbz_geo["features"][0]["properties"] if sbz_geo.get("features") else {}
keys0  = list(props0.keys())

def find_field(keys, cands):
    lm = {k.lower(): k for k in keys}
    for c in cands:
        if c.lower() in lm:
            return lm[c.lower()]
    return None

name_candidates = ["STADTBZNAM","BEZIRK","NAME","Stadtbezirk","stadtbezirk","bezirk","GEN","RS"]
b1_candidates   = ["belastung1","BELASTUNG1"]
b2_candidates   = ["belastung2","BELASTUNG2"]
b3_candidates   = ["belastung3","BELASTUNG3"]

actual_name = find_field(keys0, name_candidates)
actual_b1   = find_field(keys0, b1_candidates)
actual_b2   = find_field(keys0, b2_candidates)
actual_b3   = find_field(keys0, b3_candidates)

# Tooltip wie bei ÖPNV: nur der Bezirksname
tooltip_fields = [actual_name] if actual_name else []
tooltip_alias  = ["Bezirk"] if actual_name else []

# ------------------------------------------------
# Popup-HTML pro Feature in properties["popup_html"] schreiben
# ------------------------------------------------
def getv(props, cands):
    for c in cands:
        for k, v in props.items():
            if k == c or k.lower() == c.lower():
                return v
    return None

def fmt_pct(v):
    try:
        return f"{float(v):.2f} %"
    except:
        return "-" if v is None else str(v)

for feat in sbz_geo.get("features", []):
    p = feat.get("properties", {}) or {}
    name = getv(p, name_candidates) or "(ohne Name)"
    b1   = getv(p, b1_candidates)
    b2   = getv(p, b2_candidates)
    b3   = getv(p, b3_candidates)

    rows = ""
    rows += (
        "<tr>"
        "<td style='padding:2px 6px;'>Einfache Belastung</td>"
        f"<td style='padding:2px 6px; text-align:right;'>{fmt_pct(b1)}</td>"
        "</tr>"
    )
    rows += (
        "<tr>"
        "<td style='padding:2px 6px;'>Doppelte Belastung</td>"
        f"<td style='padding:2px 6px; text-align:right;'>{fmt_pct(b2)}</td>"
        "</tr>"
    )
    rows += (
        "<tr>"
        "<td style='padding:2px 6px;'>Dreifache Belastung</td>"
        f"<td style='padding:2px 6px; text-align:right;'>{fmt_pct(b3)}</td>"
        "</tr>"
    )

    popup_html = (
        "<div class='vz-popup' "
        "style=\"font-family:system-ui,'Segoe UI',Arial;"
        "font-size:13px; line-height:1.35; min-width:320px;\">"
        f"<h4 style='margin:0 0 8px; font-size:14px;'>{name}</h4>"
        "<div style='font-weight:600;'>Anteil der Stadtteilfläche mit einfacher, doppelter und dreifacher Umweltbelastung</div>"
        "<table style='width:100%; border-collapse:collapse; margin-top:4px;'>"
        "<tbody>"
        f"{rows}"
        "</tbody>"
        "</table>"
        "</div>"
    )

    p["popup_html"] = popup_html
    feat["properties"] = p

# ------------------------------------------------
# Bezirke-Layer wie bei ÖPNV: GeoJsonTooltip + GeoJsonPopup
#   + Pane 'districts_top', damit sie ganz oben liegen (unterhalb der Popups)
# ------------------------------------------------
fg_bezirke = folium.FeatureGroup(name="Stadtbezirke (Umriss)", show=True, control=False)

bez_kwargs = dict(
    data=sbz_geo,
    style_function=style_bezirke,
    highlight_function=highlight_bezirke,
    popup=folium.GeoJsonPopup(
        fields=["popup_html"],
        aliases=[""],
        localize=False,
        labels=False,
        parse_html=True,
        max_width=520
    ),
    pane="districts_top",
)

if tooltip_fields:
    bez_kwargs["tooltip"] = folium.GeoJsonTooltip(
        fields=tooltip_fields,
        aliases=tooltip_alias,
        sticky=False
    )

folium.GeoJson(**bez_kwargs).add_to(fg_bezirke)
fg_bezirke.add_to(m)

# ------------------------------------------------
# Overlap-Layer + Gesamt-Layer
# ------------------------------------------------
with open(B1_GJ,"r",encoding="utf-8") as f: b1_geo = json.load(f)
with open(B2_GJ,"r",encoding="utf-8") as f: b2_geo = json.load(f)
with open(B3_GJ,"r",encoding="utf-8") as f: b3_geo = json.load(f)

with open(AK_GJ,"r",encoding="utf-8") as f: ak_geo = json.load(f)
with open(VI_GJ,"r",encoding="utf-8") as f: vi_geo = json.load(f)
with open(OL_GJ,"r",encoding="utf-8") as f: ol_geo = json.load(f)

folium.GeoJson(
    b1_geo,
    name="Einfache Belastung",
    style_function=style_cat(COL_B1)
).add_to(m)

folium.GeoJson(
    b2_geo,
    name="Doppelte Belastung",
    style_function=style_cat(COL_B2)
).add_to(m)

folium.GeoJson(
    b3_geo,
    name="Dreifache Belastung",
    style_function=style_cat(COL_B3)
).add_to(m)

folium.GeoJson(
    ol_geo,
    name="Olfaktorische Belastung",
    style_function=style_cat(COL_OL),
    show=False
).add_to(m)

folium.GeoJson(
    vi_geo,
    name="Visuelle Belastung",
    style_function=style_cat(COL_VI),
    show=False
).add_to(m)

folium.GeoJson(
    ak_geo,
    name="Akustische Belastung",
    style_function=style_cat(COL_AK),
    show=False
).add_to(m)

folium.LayerControl(collapsed=False).add_to(m)

# ------------------------------------------------
# Legende unten links
# ------------------------------------------------
legend_html = f"""
<div style="
    position: fixed;
    bottom: 20px;
    left: 20px;
    z-index: 9999;
    background: rgba(255,255,255,0.95);
    padding: 10px 12px;
    border-radius: 6px;
    border: 1px solid #ccc;
    font-family: system-ui,'Segoe UI',Arial;
    font-size: 12px;
">
  <b>Legende</b><br>
  <div style="margin-top:4px;">
    <span style="display:inline-block;width:14px;height:2px;
                 background:#222222;margin-right:6px;"></span>
    Stadtbezirke (Umriss)
  </div>
  <div>
    <span style="display:inline-block;width:14px;height:14px;
                 background:{COL_B1};border:1px solid #555;margin-right:6px;"></span>
    Einfache Belastung
  </div>
  <div>
    <span style="display:inline-block;width:14px;height:14px;
                 background:{COL_B2};border:1px solid #555;margin-right:6px;"></span>
    Doppelte Belastung
  </div>
  <div>
    <span style="display:inline-block;width:14px;height:14px;
                 background:{COL_B3};border:1px solid #555;margin-right:6px;"></span>
    Dreifache Belastung
  </div>
  <div style="margin-top:4px;">
    <span style="display:inline-block;width:14px;height:14px;
                 background:{COL_OL};border:1px solid #555;margin-right:6px;"></span>
    Olfaktorische Belastung
  </div>
  <div>
    <span style="display:inline-block;width:14px;height:14px;
                 background:{COL_VI};border:1px solid #555;margin-right:6px;"></span>
    Visuelle Belastung
  </div>
  <div>
    <span style="display:inline-block;width:14px;height:14px;
                 background:{COL_AK};border:1px solid #555;margin-right:6px;"></span>
    Akustische Belastung
  </div>
</div>
"""
m.get_root().html.add_child(Element(legend_html))

# ------------------------------------------------
# Info-Box unten rechts
# ------------------------------------------------
info_html = """
<div id="info-belastung" style="
    position: fixed;
    bottom: 20px;
    right: 20px;
    z-index: 9999;
    font-family: system-ui,'Segoe UI',Arial;
    font-size: 12px;
">
  <div onclick="var b=document.getElementById('info-belastung-body');
                b.style.display = (b.style.display==='none' || b.style.display==='') ? 'block' : 'none';"
       style="background: rgba(255,255,255,0.9);
              padding: 6px 10px;
              border-radius: 8px;
              box-shadow: 0 1px 6px rgba(0,0,0,0.15);
              cursor: pointer;
              font-weight: 600%;">
    Info zu einfacher / doppelter / dreifacher Belastung ▾
  </div>
  <div id="info-belastung-body" style="
        display: none;
        margin-top: 4px;
        background: rgba(255,255,255,0.95);
        padding: 8px 10px;
        border-radius: 8px;
        box-shadow: 0 1px 6px rgba(0,0,0,0.15);
        max-width: 260px;
  ">

    <b>Einfache Belastung</b><br>
    Es liegt genau eine Belastungsart vor
    (olfaktorisch <i>oder</i> visuell <i>oder</i> akustisch).<br><br>

    <b>Doppelte Belastung</b><br>
    Zwei Belastungsarten treten gleichzeitig auf
    (z.&nbsp;B. visuell <i>und</i> akustisch).<br><br>

    <b>Dreifache Belastung</b><br>
    Alle drei Belastungsarten (olfaktorisch, visuell und akustisch)
    treten gleichzeitig auf.
  </div>
</div>
"""
m.get_root().html.add_child(Element(info_html))

# --- HTML speichern
HTML_OUT = OUT_UML / "umweltbelastung_map.html"
m.save(str(HTML_OUT))
print("✅ HTML gespeichert:", HTML_OUT)


def build_zwischenergebnisse(stadtbezirke, OUT, sbzname="STADTBZNAM", sbznr="STADTBZNR"):
    """
    Erstellt im Ordner OUT/nachhaltigkeitsindex_gesamt eine Feature-Class
    'zwischenergebnisse' (Kopie von stadtbezirke, falls noch nicht vorhanden)
    und hängt dann die Ergebnisfelder aus den CSV-Ergebnissen an.
    """

    import arcpy
    from pathlib import Path

    arcpy.env.overwriteOutput = True

    # ------------------------------------------------------------
    # 1. Zielordner & GDB anlegen
    # ------------------------------------------------------------
    gesamt_folder = OUT / "nachhaltigkeitsindex_gesamt"
    gesamt_folder.mkdir(parents=True, exist_ok=True)

    out_gdb = gesamt_folder / "zwischenergebnisse.gdb"
    if not arcpy.Exists(str(out_gdb)):
        arcpy.management.CreateFileGDB(str(gesamt_folder), "zwischenergebnisse.gdb")

    out_fc = out_gdb / "zwischenergebnisse"

    # ------------------------------------------------------------
    # 2. Ergebnis-FC erzeugen oder laden
    # ------------------------------------------------------------
    if arcpy.Exists(str(out_fc)):
        print(f"✔ Ergebnis-FC existiert bereits: {out_fc}")
    else:
        arcpy.management.CopyFeatures(str(stadtbezirke), str(out_fc))
        print(f"✔ Ergebnis-FC neu erstellt: {out_fc}")

    # Felder im Ergebnis-FC nachschlagen (für Typvergleich)
    def _field_dict(fc_path):
        return {f.name: f for f in arcpy.ListFields(fc_path)}

    base_fields = _field_dict(str(out_fc))

    # ------------------------------------------------------------
    # Helper: alte Ziel-Felder löschen
    # ------------------------------------------------------------
    def safe_delete_fields(fc_path, fields):
        existing = [f.name for f in arcpy.ListFields(fc_path)]
        to_del = [f for f in fields if f in existing]
        if to_del:
            arcpy.management.DeleteField(fc_path, to_del)
            print(f"  → Alte Felder gelöscht: {to_del}")

    # ------------------------------------------------------------
    # Helper: CSV/Tabelle joinen
    # ------------------------------------------------------------
    def _join_csv(subfolder, csv_name, temp_name, fields):
        """
        subfolder: Unterordner in OUT (z.B. 'oepnv_ergebnisse')
        csv_name:  Name der CSV-Datei
        temp_name: Name der Tabelle in der GDB
        fields:    Liste der zu übernehmenden Felder
        """
        csv_path = OUT / subfolder / csv_name
        if not csv_path.exists():
            print(f"⚠ Datei nicht gefunden: {csv_path}")
            return

        tmp_table = out_gdb / temp_name
        if arcpy.Exists(str(tmp_table)):
            arcpy.management.Delete(str(tmp_table))

        # CSV/FC → Tabelle in GDB
        arcpy.conversion.TableToTable(str(csv_path), str(out_gdb), temp_name)

        # Ziel-Felder im Ergebnis-FC aufräumen
        safe_delete_fields(str(out_fc), fields)

        # Feldinfos der Join-Tabelle
        join_fields = _field_dict(str(tmp_table))

        # Join-Feld bestimmen (bevorzugt Nummer, sonst Name)
        def compatible(name):
            return (
                name in base_fields
                and name in join_fields
                and base_fields[name].type == join_fields[name].type
            )

        if compatible(sbznr):
            in_field = join_field = sbznr
        elif compatible(sbzname):
            in_field = join_field = sbzname
        else:
            # letzte Rettung: gleicher Name ohne Typprüfung
            for cand in (sbznr, sbzname):
                if cand in base_fields and cand in join_fields:
                    in_field = join_field = cand
                    break
            else:
                print(f"⚠ Kein gemeinsames Join-Feld für {csv_name} gefunden.")
                print("  Basis-Felder:", list(base_fields.keys()))
                print("  Join-Felder :", list(join_fields.keys()))
                return

        print(f"  → Join {csv_name} über Feld '{in_field}'")

        arcpy.management.JoinField(
            in_data=str(out_fc),
            in_field=in_field,
            join_table=str(tmp_table),
            join_field=join_field,
            fields=fields,
        )

        print(f"  → Felder {fields} aus {csv_name} angehängt.")

    # ------------------------------------------------------------
    # 4. Alle Joins ausführen
    # ------------------------------------------------------------
    _join_csv(
        "oepnv_ergebnisse",
        "oepnv_ergebnis.csv",
        "oepnv_join",
        ["pro_150", "pro_300", "pro_500", "pro_750", "pro_1000"],
    )

    _join_csv(
        "umweltbelastung_ergebnisse",
        "umweltbelastung_ergebnis.csv",
        "umwelt_join",
        ["belastung1", "belastung2", "belastung3"],
    )

    _join_csv(
        "verstaedterung_ergebnisse",
        "verstaedterung_out.csv",
        "verst_join",
        ["f_inan_pro", "f_inten_m2"],
    )

    _join_csv(
        "gruenflaeche_ergebnisse",
        "gruenflaeche_ergebnis.csv",
        "gruen_join",
        ["pro_in300", "GRUENQM_PRO_EW"],
    )

    _join_csv(
        "15min_ergebnisse",
        "15min_ergebnis.csv",
        "min15_join",
        ["pro_alle", "pro_zone1", "pro_zone2"],
    )

    print("✔ Alle Joins abgeschlossen.")
    print(f"→ Ergebnis-Feature-Class: {out_fc}")

    return out_fc


zw = build_zwischenergebnisse(stadtbezirke, OUT, sbzname=sbzname, sbznr=sbznr)


def build_zielerreichungsgrad(
    OUT,
    sbzname=sbzname,
    sbznr=sbznr,
    ref_gruen_ew=50.0,      # Referenzwert m² Grünfläche / EW
    ref_verst_int=295.5     # Referenzwert m² SuV / EW
):
    """
    Erstellt in OUT/nachhaltigkeitsindex_gesamt/zwischenergebnisse.gdb
    eine Tabelle 'zielerreichungsgrad' (ohne Geometrie), basierend auf
    den Werten aus der Feature-Class 'zwischenergebnisse'.

    In 'zielerreichungsgrad' werden nur übernommen:
      - Schlüssel: sbznr, sbzname
      - Zielerreichungsgrade:
          ZE_OEPNV_150, ZE_OEPNV_300, ZE_OEPNV_500, ZE_OEPNV_750, ZE_OEPNV_1000
          ZE_GRUEN_ZUGANG, ZE_GRUEN_EW
          ZE_UB_BEL1, ZE_UB_BEL2, ZE_UB_BEL3
          ZE_15_ALLE, ZE_15_ALLE1, ZE_15_ALLE2
          ZE_VERST_FLAECHE, ZE_VERST_INTENSITAET
    """

    import arcpy
    from pathlib import Path

    arcpy.env.overwriteOutput = True

    # ------------------------------------------------------------
    # 1. Pfade & Quellen setzen
    # ------------------------------------------------------------
    gesamt_folder = OUT / "nachhaltigkeitsindex_gesamt"
    out_gdb = gesamt_folder / "zwischenergebnisse.gdb"

    src_fc = out_gdb / "zwischenergebnisse"
    ziel_tab = out_gdb / "zielerreichungsgrad"

    if not arcpy.Exists(str(src_fc)):
        raise RuntimeError(f"Quelle 'zwischenergebnisse' nicht gefunden: {src_fc}")

    # vorhandene Ziel-Tabelle ggf. löschen
    if arcpy.Exists(str(ziel_tab)):
        arcpy.management.Delete(str(ziel_tab))

    # ------------------------------------------------------------
    # 2. Tabelle neu anlegen
    # ------------------------------------------------------------
    arcpy.management.CreateTable(str(out_gdb), "zielerreichungsgrad")
    print(f"✔ Tabelle 'zielerreichungsgrad' erstellt: {ziel_tab}")

    # Feldinfos aus Quelle holen (für sbznr/sbzname)
    src_fields = {f.name: f for f in arcpy.ListFields(str(src_fc))}

    def _copy_field_def(src_field_name):
        """Legt in der Zieltabelle ein Feld mit gleichem Typ/Length an."""
        f = src_fields[src_field_name]
        kwargs = {
            "in_table": str(ziel_tab),
            "field_name": f.name,
            "field_type": f.type,
        }
        if f.type in ("Double", "Single"):
            kwargs["field_precision"] = f.precision
            kwargs["field_scale"] = f.scale
        elif f.type in ("Integer", "SmallInteger"):
            kwargs["field_precision"] = f.precision
        elif f.type == "String":
            kwargs["field_length"] = f.length

        arcpy.management.AddField(**kwargs)

    # Schlüssel-Felder wie in Quelle anlegen
    for key in (sbznr, sbzname):
        if key not in src_fields:
            raise RuntimeError(f"Schlüsselfeld '{key}' fehlt in 'zwischenergebnisse'.")
        _copy_field_def(key)

    # ------------------------------------------------------------
    # 3. Zielerreichungs-Felder anlegen (DOUBLE, 2 Nachkommastellen)
    # ------------------------------------------------------------
    ziel_felder = [
        # 1. ÖPNV
        "ZE_OEPNV_150",
        "ZE_OEPNV_300",
        "ZE_OEPNV_500",
        "ZE_OEPNV_750",
        "ZE_OEPNV_1000",

        # 2. Grünflächen
        "ZE_GRUEN_ZUGANG",
        "ZE_GRUEN_EW",

        # 3. Umweltbelastung (ohne 'keine')
        "ZE_UB_BEL1",
        "ZE_UB_BEL2",
        "ZE_UB_BEL3",

        # 4. 15-Minuten-Stadt
        "ZE_15_ALLE",
        "ZE_15_ALLE1",
        "ZE_15_ALLE2",

        # 5. Verstädterung
        "ZE_VERST_FLAECHE",
        "ZE_VERST_INTENSITAET",
    ]

    for name in ziel_felder:
        arcpy.management.AddField(
            in_table=str(ziel_tab),
            field_name=name,
            field_type="DOUBLE",
            field_precision=10,
            field_scale=2
        )

    # ------------------------------------------------------------
    # 4. Werte aus zwischenergebnisse lesen & Zielerreichung berechnen
    # ------------------------------------------------------------
    # Eingabefelder aus Quelle
    in_fields = [
        sbznr, sbzname,
        "pro_150", "pro_300", "pro_500", "pro_750", "pro_1000",
        "pro_in300", "GRUENQM_PRO_EW",
        "belastung1", "belastung2", "belastung3",
        "pro_alle", "pro_zone1", "pro_zone2",
        "f_inan_pro", "f_inten_m2",
    ]

    # Felder in der Zieltabelle (gleiche Reihenfolge wie InsertCursor)
    out_fields = [
        sbznr, sbzname,
        "ZE_OEPNV_150", "ZE_OEPNV_300", "ZE_OEPNV_500", "ZE_OEPNV_750", "ZE_OEPNV_1000",
        "ZE_GRUEN_ZUGANG", "ZE_GRUEN_EW",
        "ZE_UB_BEL1", "ZE_UB_BEL2", "ZE_UB_BEL3",
        "ZE_15_ALLE", "ZE_15_ALLE1", "ZE_15_ALLE2",
        "ZE_VERST_FLAECHE", "ZE_VERST_INTENSITAET",
    ]

    def r2(val):
        """Rundet auf 2 Nachkommastellen, lässt None durch."""
        return None if val is None else round(val, 2)

    def _safe_sum(*vals):
        """Summiert nur nicht-None-Werte; wenn alle None → None."""
        nums = [v for v in vals if v is not None]
        if not nums:
            return None
        return sum(nums)

    with arcpy.da.SearchCursor(str(src_fc), in_fields) as s_cur, \
         arcpy.da.InsertCursor(str(ziel_tab), out_fields) as i_cur:

        for row in s_cur:
            (
                bez_nr, bez_name,
                pro_150, pro_300, pro_500, pro_750, pro_1000,
                pro_in300, gruen_qm_ew,
                bel1, bel2, bel3,
                pro_alle, pro_zone1, pro_zone2,
                f_inan_pro, f_inten_m2
            ) = row

            # ---------- 1. ÖPNV ----------
            ze_oepnv_150  = r2(pro_150)
            ze_oepnv_300  = r2(pro_300)
            ze_oepnv_500  = r2(pro_500)
            ze_oepnv_750  = r2(pro_750)
            ze_oepnv_1000 = r2(pro_1000)

            # ---------- 2. Grünflächen ----------
            ze_gruen_zugang = r2(pro_in300)

            if gruen_qm_ew is None:
                ze_gruen_ew = None
            else:
                ze_gruen_ew = r2(min(gruen_qm_ew / ref_gruen_ew, 1.0) * 100.0)

            # ---------- 3. Umweltbelastungen ----------
            ze_ub_bel1 = None if bel1 is None else r2(100.0 - bel1)
            ze_ub_bel2 = None if bel2 is None else r2(100.0 - bel2)
            ze_ub_bel3 = None if bel3 is None else r2(100.0 - bel3)

            # ---------- 4. 15-Minuten-Stadt ----------
            # kumuliert:
            ze_15_alle  = r2(_safe_sum(pro_alle))
            ze_15_alle1 = r2(_safe_sum(pro_alle, pro_zone1))
            ze_15_alle2 = r2(_safe_sum(pro_alle, pro_zone1, pro_zone2))

            # ---------- 5. Verstädterung ----------
            ze_verst_flaeche = None if f_inan_pro is None else r2(100.0 - f_inan_pro)

            if f_inten_m2 is None or f_inten_m2 <= 0:
                ze_verst_int = None
            else:
                ze_verst_int = r2(min(ref_verst_int / f_inten_m2, 1.0) * 100.0)

            # Zeile in Ziel-Tabelle schreiben
            i_cur.insertRow([
                bez_nr, bez_name,
                ze_oepnv_150, ze_oepnv_300, ze_oepnv_500, ze_oepnv_750, ze_oepnv_1000,
                ze_gruen_zugang, ze_gruen_ew,
                ze_ub_bel1, ze_ub_bel2, ze_ub_bel3,
                ze_15_alle, ze_15_alle1, ze_15_alle2,
                ze_verst_flaeche, ze_verst_int,
            ])

    print("✔ Zielerreichungsgrade-Tabelle erstellt und berechnet.")
    print(f"→ Ergebnistabelle: {ziel_tab}")

    return ziel_tab


ziel_tab = build_zielerreichungsgrad(OUT)


def build_nachhaltigkeitsindex_ges(
    OUT,
    # Gewichte der Oberkategorien (relativ zueinander) für die Basistabelle
    w_oepnv=1.0,
    w_gruen=1.0,
    w_ub=1.0,
    w_15=1.0,
    w_verst=1.0,
):
    """
    Erstellt eine GDB OUT/nachhaltigkeitsindex_ges/nachhaltigkeitsindex_ges.gdb
    mit mehreren Tabellen:

      - 'nachhaltigkeitsindex_ges'           → Basis (alle Oberkategorien gleich stark wie durch w_* vorgegeben)
      - 'nachhaltigkeitsindex_ges_oepnv2'    → ÖPNV doppelt so stark wie die anderen
      - 'nachhaltigkeitsindex_ges_gruen2'    → Grün doppelt so stark wie die anderen
      - 'nachhaltigkeitsindex_ges_ub2'       → Umweltbelastung doppelt so stark wie die anderen
      - 'nachhaltigkeitsindex_ges_15min2'    → 15-Minuten-Stadt doppelt so stark wie die anderen
      - 'nachhaltigkeitsindex_ges_verst2'    → Verstädterung doppelt so stark wie die anderen

    In jeder Tabelle wird ein Feld 'index_ges' berechnet:

    - Alle ZE_* Felder werden auf [0–1] normiert (Wert / 100)
    - Mit Indikatorgewichten multipliziert
    - Zum Gesamtindex (0–100) aggregiert

    Innerhalb der Oberkategorien:
      - ÖPNV: 5 Unterkategorien → gleiches Gewicht
      - Grün: 2 Unterkategorien → gleiches Gewicht
      - 15-Min-Stadt: 3 Unterkategorien → gleiches Gewicht
      - Verstädterung: 2 Unterkategorien → gleiches Gewicht
      - Umweltbelastung:
          ZE_UB_BEL1  : Faktor 1
          ZE_UB_BEL2  : Faktor 2
          ZE_UB_BEL3  : Faktor 3
        Diese werden so skaliert, dass ihre Summe = w_ub ist.
    """

    import arcpy
    from pathlib import Path

    arcpy.env.overwriteOutput = True

    # --------------------------------------------------------
    # 1. Quelle: zielerreichungsgrad in zwischenergebnisse.gdb
    # --------------------------------------------------------
    src_folder = OUT / "nachhaltigkeitsindex_gesamt"
    src_gdb = src_folder / "zwischenergebnisse.gdb"
    src_tab = src_gdb / "zielerreichungsgrad"

    if not arcpy.Exists(str(src_tab)):
        raise RuntimeError(f"Quelle 'zielerreichungsgrad' nicht gefunden: {src_tab}")

    # --------------------------------------------------------
    # 2. Ziel-GDB anlegen
    # --------------------------------------------------------
    ziel_folder = OUT / "nachhaltigkeitsindex_gesamt"
    ziel_folder.mkdir(parents=True, exist_ok=True)

    ziel_gdb = ziel_folder / "nachhaltigkeitsindex_ges.gdb"
    if not arcpy.Exists(str(ziel_gdb)):
        arcpy.management.CreateFileGDB(str(ziel_folder), "nachhaltigkeitsindex_ges.gdb")

    # --------------------------------------------------------
    # 3. Feldgruppen + Hilfsfunktion für die Index-Berechnung
    # --------------------------------------------------------
    oepnv_fields = [
        "ZE_OEPNV_150",
        "ZE_OEPNV_300",
        "ZE_OEPNV_500",
        "ZE_OEPNV_750",
        "ZE_OEPNV_1000",
    ]
    gruen_fields = [
        "ZE_GRUEN_ZUGANG",
        "ZE_GRUEN_EW",
    ]
    ub_fields = [
        "ZE_UB_BEL1",
        "ZE_UB_BEL2",
        "ZE_UB_BEL3",
    ]
    min15_fields = [
        "ZE_15_ALLE",
        "ZE_15_ALLE1",
        "ZE_15_ALLE2",
    ]
    verst_fields = [
        "ZE_VERST_FLAECHE",
        "ZE_VERST_INTENSITAET",
    ]

    ze_fields = (
        oepnv_fields
        + gruen_fields
        + ub_fields
        + min15_fields
        + verst_fields
    )

    def _compute_index_for_table(
        ziel_tab_path,
        w_oepnv_loc,
        w_gruen_loc,
        w_ub_loc,
        w_15_loc,
        w_verst_loc,
    ):
        """
        Berechnet 'index_ges' für eine gegebene Tabelle ziel_tab_path
        auf Basis der übergebenen Oberkategorien-Gewichte.
        """

        # -------------------------------
        # 1) Gewichte vorbereiten
        # -------------------------------
        weights_pre = {}

        # ÖPNV: gleich verteilt auf 5 Felder
        if w_oepnv_loc != 0:
            w_each = w_oepnv_loc / float(len(oepnv_fields))
            for f in oepnv_fields:
                weights_pre[f] = w_each

        # Grün: gleich verteilt auf 2 Felder
        if w_gruen_loc != 0:
            w_each = w_gruen_loc / float(len(gruen_fields))
            for f in gruen_fields:
                weights_pre[f] = w_each

        # Umweltbelastung: BEL1:1, BEL2:2, BEL3:3 → skaliert auf Summe w_ub_loc
        if w_ub_loc != 0:
            raw = [1.0, 2.0, 3.0]
            factor = w_ub_loc / sum(raw)   # verteilt w_ub_loc auf 1+2+3=6 Teile
            ub_raw_weights = [r * factor for r in raw]
            for f, w in zip(ub_fields, ub_raw_weights):
                weights_pre[f] = w

        # 15-Minuten-Stadt: gleich verteilt auf 3 Felder
        if w_15_loc != 0:
            w_each = w_15_loc / float(len(min15_fields))
            for f in min15_fields:
                weights_pre[f] = w_each

        # Verstädterung: gleich verteilt auf 2 Felder
        if w_verst_loc != 0:
            w_each = w_verst_loc / float(len(verst_fields))
            for f in verst_fields:
                weights_pre[f] = w_each

        # Sicherstellen, dass jede ZE-Spalte ein Gewicht hat (sonst 0)
        for f in ze_fields:
            weights_pre.setdefault(f, 0.0)

        # Gesamtsumme der Rohgewichte
        total_pre = sum(weights_pre.values())
        if total_pre == 0:
            raise RuntimeError("Alle Gewichte sind 0 – bitte w_* Parameter höher setzen.")

        # Normierte Gewichte → Summe = 1
        weights = {f: w / total_pre for f, w in weights_pre.items()}

        print(f"Gewichte für {ziel_tab_path} (normiert, Summe = 1):")
        for f in ze_fields:
            print(f"  {f}: {weights[f]:.4f}")

        # -------------------------------
        # 2) Feld 'index_ges' anlegen
        # -------------------------------
        if "index_ges" not in [fld.name for fld in arcpy.ListFields(str(ziel_tab_path))]:
            arcpy.management.AddField(
                in_table=str(ziel_tab_path),
                field_name="index_ges",
                field_type="DOUBLE",
                field_precision=10,
                field_scale=2,
            )
            print(f"✔ Feld 'index_ges' angelegt in {ziel_tab_path}.")

        # -------------------------------
        # 3) index_ges pro Zeile berechnen
        # -------------------------------
        cursor_fields = ze_fields + ["index_ges"]

        with arcpy.da.UpdateCursor(str(ziel_tab_path), cursor_fields) as cursor:
            for row in cursor:
                ze_values = {f: row[i] for i, f in enumerate(ze_fields)}

                index_raw = 0.0
                for f in ze_fields:
                    val = ze_values[f]
                    if val is None:
                        continue   # fehlende Werte tragen 0 bei
                    index_raw += (val / 100.0) * weights[f]

                index_val = round(index_raw * 100.0, 2)
                row[-1] = index_val
                cursor.updateRow(row)

        print(f"✔ Gesamtindex 'index_ges' berechnet für {ziel_tab_path}.")

    # --------------------------------------------------------
    # 4. Basistabelle (wie bisher)
    # --------------------------------------------------------
    basis_tab = ziel_gdb / "nachhaltigkeitsindex_ges"
    if arcpy.Exists(str(basis_tab)):
        arcpy.management.Delete(str(basis_tab))

    arcpy.management.CopyRows(str(src_tab), str(basis_tab))
    print(f"✔ Basistabelle kopiert nach: {basis_tab}")

    _compute_index_for_table(
        basis_tab,
        w_oepnv_loc=w_oepnv,
        w_gruen_loc=w_gruen,
        w_ub_loc=w_ub,
        w_15_loc=w_15,
        w_verst_loc=w_verst,
    )

    # --------------------------------------------------------
    # 5. Szenarien: jede Oberkategorie doppelt so stark wie die anderen
    #    (relative Gewichte, werden in _compute_index_for_table normalisiert)
    # --------------------------------------------------------
    scenarios = {
        "oepnv2": dict(w_oepnv_loc=2.0, w_gruen_loc=1.0, w_ub_loc=1.0, w_15_loc=1.0, w_verst_loc=1.0),
        "gruen2": dict(w_oepnv_loc=1.0, w_gruen_loc=2.0, w_ub_loc=1.0, w_15_loc=1.0, w_verst_loc=1.0),
        "ub2":    dict(w_oepnv_loc=1.0, w_gruen_loc=1.0, w_ub_loc=2.0, w_15_loc=1.0, w_verst_loc=1.0),
        "15min2": dict(w_oepnv_loc=1.0, w_gruen_loc=1.0, w_ub_loc=1.0, w_15_loc=2.0, w_verst_loc=1.0),
        "verst2": dict(w_oepnv_loc=1.0, w_gruen_loc=1.0, w_ub_loc=1.0, w_15_loc=1.0, w_verst_loc=2.0),
    }

    for suffix, ws in scenarios.items():
        tab = ziel_gdb / f"nachhaltigkeitsindex_ges_{suffix}"
        if arcpy.Exists(str(tab)):
            arcpy.management.Delete(str(tab))

        arcpy.management.CopyRows(str(src_tab), str(tab))
        print(f"✔ Szenario-Tabelle kopiert nach: {tab}")

        _compute_index_for_table(
            tab,
            **ws
        )

    print("✔ Alle Indizes berechnet.")
    print(f"→ Basis-Tabelle: {basis_tab}")
    print("→ Szenario-Tabellen mit 2x Gewicht pro Oberkategorie liegen in derselben GDB.")

    # Rückgabewert wie bisher: die Basistabelle
    return basis_tab


build_nachhaltigkeitsindex_ges(
    OUT,
    w_oepnv=1.0,
    w_gruen=1.0,
    w_ub=1.0,
    w_15=1.0,
    w_verst=1.0,
)


def build_zwischenergebnisse_stadt(OUT, stadt):
    """
    Erstellt in OUT/nachhaltigkeitsindex_gesamt/zwischenergebnisse.gdb
    eine Tabelle 'zwischenergebnisse_stadt' mit einer Zeile für die Stadt.

    Die Tabelle enthält:
      - STADT (Name, übergeben als Parameter)
      - Mittelwerte aller relevanten Indikatorfelder aus 'zwischenergebnisse':

          pro_150, pro_300, pro_500, pro_750, pro_1000
          pro_in300, GRUENQM_PRO_EW
          belastung1, belastung2, belastung3
          pro_alle, pro_zone, pro_zone2
          f_inan_pro, f_inten_m2
    """

    import arcpy
    from pathlib import Path

    arcpy.env.overwriteOutput = True

    # --------------------------------------------------------
    # 1. Quelle: zwischenergebnisse
    # --------------------------------------------------------
    gesamt_folder = OUT / "nachhaltigkeitsindex_gesamt"
    gdb = gesamt_folder / "zwischenergebnisse.gdb"
    src_fc = gdb / "zwischenergebnisse"

    if not arcpy.Exists(str(src_fc)):
        raise RuntimeError(f"Quelle 'zwischenergebnisse' nicht gefunden: {src_fc}")

    # --------------------------------------------------------
    # 2. Zieltabelle anlegen
    # --------------------------------------------------------
    ziel_tab = gdb / "zwischenergebnisse_stadt"
    if arcpy.Exists(str(ziel_tab)):
        arcpy.management.Delete(str(ziel_tab))

    arcpy.management.CreateTable(str(gdb), "zwischenergebnisse_stadt")
    print(f"✔ Tabelle 'zwischenergebnisse_stadt' erstellt: {ziel_tab}")

    # Feldliste der Indikatoren (wie in zwischenergebnisse genutzt)
    indi_fields = [
        "pro_150", "pro_300", "pro_500", "pro_750", "pro_1000",
        "pro_in300", "GRUENQM_PRO_EW",
        "belastung1", "belastung2", "belastung3",
        "pro_alle", "pro_zone1", "pro_zone2",
        "f_inan_pro", "f_inten_m2",
    ]

    # Feld STADT
    arcpy.management.AddField(
        in_table=str(ziel_tab),
        field_name="STADT",
        field_type="TEXT",
        field_length=100,
    )

    # Indikatorfelder als DOUBLE (2 Nachkommastellen)
    for f in indi_fields:
        arcpy.management.AddField(
            in_table=str(ziel_tab),
            field_name=f,
            field_type="DOUBLE",
            field_precision=10,
            field_scale=2,
        )

    # --------------------------------------------------------
    # 3. Mittelwerte je Feld über alle Stadtbezirke berechnen
    # --------------------------------------------------------
    sums = {f: 0.0 for f in indi_fields}
    counts = {f: 0 for f in indi_fields}

    with arcpy.da.SearchCursor(str(src_fc), indi_fields) as cur:
        for row in cur:
            for i, f in enumerate(indi_fields):
                val = row[i]
                if val is None:
                    continue
                sums[f] += float(val)
                counts[f] += 1

    def mean_or_none(f):
        if counts[f] == 0:
            return None
        return round(sums[f] / counts[f], 2)

    # --------------------------------------------------------
    # 4. Eine Zeile in zwischenergebnisse_stadt einfügen
    # --------------------------------------------------------
    insert_fields = ["STADT"] + indi_fields

    with arcpy.da.InsertCursor(str(ziel_tab), insert_fields) as icur:
        row = [stadt]
        row.extend([mean_or_none(f) for f in indi_fields])
        icur.insertRow(row)

    print("✔ Stadt-Zwischenergebnisse berechnet.")
    print(f"→ Ergebnistabelle: {ziel_tab}")

    return ziel_tab


zw_stadt = build_zwischenergebnisse_stadt(OUT, stadt)


def build_stadtbewertung(
    OUT,
    stadt,
    w_oepnv=1.0,
    w_gruen=1.0,
    w_ub=1.0,
    w_15=1.0,
    w_verst=1.0,
):
    """
    Erzeugt in OUT/nachhaltigkeitsindex_ges/nachhaltigkeitsindex_ges.gdb
    eine Tabelle 'stadtbewertung' mit einer Zeile für die Stadt:

      STADT
      alle ZE_* Mittelwerte über die Stadtbezirke
      INDEX_MITTEL  = Mittelwert der Bezirks-Indizes (index_ges)
      INDEX_AUS_ZE  = Index, berechnet aus den ZE-Mittelwerten
                      mit denselben Gewichten wie in build_nachhaltigkeitsindex_ges

    Gewichte:
      - Oberkategorien: w_oepnv, w_gruen, w_ub, w_15, w_verst
      - ÖPNV/Grün/15Min/Verst: innerhalb gleich verteilt
      - Umwelt: BEL1 : BEL2 : BEL3 = 1 : 2 : 3 (auf w_ub skaliert)
    """

    import arcpy
    from pathlib import Path

    arcpy.env.overwriteOutput = True

    # --------------------------------------------------------
    # 1. Quelle: nachhaltigkeitsindex_ges
    # --------------------------------------------------------
    ziel_folder = OUT / "nachhaltigkeitsindex_ges"
    ziel_gdb = ziel_folder / "nachhaltigkeitsindex_ges.gdb"
    src_tab = ziel_gdb / "nachhaltigkeitsindex_ges"

    if not arcpy.Exists(str(src_tab)):
        raise RuntimeError(f"Quelle 'nachhaltigkeitsindex_ges' nicht gefunden: {src_tab}")

    # --------------------------------------------------------
    # 2. Feldlisten & Gewichte (wie in build_nachhaltigkeitsindex_ges)
    # --------------------------------------------------------
    oepnv_fields = [
        "ZE_OEPNV_150",
        "ZE_OEPNV_300",
        "ZE_OEPNV_500",
        "ZE_OEPNV_750",
        "ZE_OEPNV_1000",
    ]
    gruen_fields = [
        "ZE_GRUEN_ZUGANG",
        "ZE_GRUEN_EW",
    ]
    ub_fields = [
        "ZE_UB_BEL1",
        "ZE_UB_BEL2",
        "ZE_UB_BEL3",
    ]
    min15_fields = [
        "ZE_15_ALLE",
        "ZE_15_ALLE1",
        "ZE_15_ALLE2",
    ]
    verst_fields = [
        "ZE_VERST_FLAECHE",
        "ZE_VERST_INTENSITAET",
    ]

    ze_fields = (
        oepnv_fields
        + gruen_fields
        + ub_fields
        + min15_fields
        + verst_fields
    )

    # Rohgewichte aufbauen
    weights_pre = {}

    # ÖPNV: gleich verteilt
    if w_oepnv != 0:
        w_each = w_oepnv / float(len(oepnv_fields))
        for f in oepnv_fields:
            weights_pre[f] = w_each

    # Grün: gleich verteilt
    if w_gruen != 0:
        w_each = w_gruen / float(len(gruen_fields))
        for f in gruen_fields:
            weights_pre[f] = w_each

    # Umwelt: 1:2:3 auf w_ub skaliert
    if w_ub != 0:
        raw = [1.0, 2.0, 3.0]
        factor = w_ub / sum(raw)  # verteilt w_ub auf 1+2+3=6 Teile
        ub_raw_weights = [r * factor for r in raw]
        for f, w in zip(ub_fields, ub_raw_weights):
            weights_pre[f] = w

    # 15-Minuten-Stadt: gleich verteilt
    if w_15 != 0:
        w_each = w_15 / float(len(min15_fields))
        for f in min15_fields:
            weights_pre[f] = w_each

    # Verstädterung: gleich verteilt
    if w_verst != 0:
        w_each = w_verst / float(len(verst_fields))
        for f in verst_fields:
            weights_pre[f] = w_each

    # Fehlende Felder bekommen 0
    for f in ze_fields:
        weights_pre.setdefault(f, 0.0)

    total_pre = sum(weights_pre.values())
    if total_pre == 0:
        raise RuntimeError("Alle Gewichte sind 0 – bitte w_* Parameter anpassen.")

    weights = {f: w / total_pre for f, w in weights_pre.items()}

    # --------------------------------------------------------
    # 3. Mittelwerte der ZE-Felder & von index_ges berechnen
    # --------------------------------------------------------
    sums = {f: 0.0 for f in ze_fields}
    counts = {f: 0 for f in ze_fields}
    sum_index = 0.0
    count_index = 0

    cursor_fields = ze_fields + ["index_ges"]

    with arcpy.da.SearchCursor(str(src_tab), cursor_fields) as cur:
        for row in cur:
            # ZE-Felder
            for i, f in enumerate(ze_fields):
                val = row[i]
                if val is None:
                    continue
                sums[f] += float(val)
                counts[f] += 1

            # index_ges
            idx_val = row[-1]
            if idx_val is not None:
                sum_index += float(idx_val)
                count_index += 1

    def mean_or_none(f):
        return None if counts[f] == 0 else sums[f] / counts[f]

    ze_means = {f: mean_or_none(f) for f in ze_fields}
    index_mean = None if count_index == 0 else sum_index / count_index

    # Index aus ZE-Mittelwerten mit gleichen Gewichten
    index_from_ze_raw = 0.0
    for f in ze_fields:
        m = ze_means[f]
        if m is None:
            continue
        index_from_ze_raw += (m / 100.0) * weights[f]

    index_from_ze = round(index_from_ze_raw * 100.0, 2)
    if index_mean is not None:
        index_mean = round(index_mean, 2)

    # --------------------------------------------------------
    # 4. Tabelle 'stadtbewertung' anlegen
    # --------------------------------------------------------
    stadt_tab = ziel_gdb / "stadtbewertung"
    if arcpy.Exists(str(stadt_tab)):
        arcpy.management.Delete(str(stadt_tab))

    arcpy.management.CreateTable(str(ziel_gdb), "stadtbewertung")
    print(f"✔ Tabelle 'stadtbewertung' erstellt: {stadt_tab}")

    # Felder: STADT + alle ZE-Mittelwerte + INDEX_MITTEL + INDEX_AUS_ZE
    arcpy.management.AddField(
        in_table=str(stadt_tab),
        field_name="STADT",
        field_type="TEXT",
        field_length=100,
    )

    for f in ze_fields:
        arcpy.management.AddField(
            in_table=str(stadt_tab),
            field_name=f,
            field_type="DOUBLE",
            field_precision=10,
            field_scale=2,
        )

    arcpy.management.AddField(
        in_table=str(stadt_tab),
        field_name="INDEX_MITTEL",
        field_type="DOUBLE",
        field_precision=10,
        field_scale=2,
    )
    arcpy.management.AddField(
        in_table=str(stadt_tab),
        field_name="INDEX_AUS_ZE",
        field_type="DOUBLE",
        field_precision=10,
        field_scale=2,
    )

    # --------------------------------------------------------
    # 5. Eine Zeile einfügen
    # --------------------------------------------------------
    def r2(val):
        return None if val is None else round(val, 2)

    insert_fields = ["STADT"] + ze_fields + ["INDEX_MITTEL", "INDEX_AUS_ZE"]

    with arcpy.da.InsertCursor(str(stadt_tab), insert_fields) as icur:
        row = [stadt]
        row.extend([r2(ze_means[f]) for f in ze_fields])
        row.append(index_mean)
        row.append(index_from_ze)
        icur.insertRow(row)

    print("✔ Stadtbewertung berechnet.")
    print(f"   INDEX_MITTEL  = {index_mean}")
    print(f"   INDEX_AUS_ZE  = {index_from_ze}")
    print(f"→ Ergebnistabelle: {stadt_tab}")

    return stadt_tab


def build_stadtbewertung(
    OUT,
    stadt,
    w_oepnv=1.0,
    w_gruen=1.0,
    w_ub=1.0,
    w_15=1.0,
    w_verst=1.0,
):
    """
    Erzeugt in OUT/nachhaltigkeitsindex_ges/nachhaltigkeitsindex_ges.gdb
    mehrere Tabellen zur Stadtbewertung:

      - 'stadtbewertung'              → Basis (mit den übergebenen w_* Oberkategorien-Gewichten)
      - 'stadtbewertung_oepnv2'       → ÖPNV doppelt so stark wie die anderen
      - 'stadtbewertung_gruen2'       → Grün doppelt so stark wie die anderen
      - 'stadtbewertung_ub2'          → Umweltbelastung doppelt so stark wie die anderen
      - 'stadtbewertung_15min2'       → 15-Minuten-Stadt doppelt so stark wie die anderen
      - 'stadtbewertung_verst2'       → Verstädterung doppelt so stark wie die anderen

    Jede Tabelle enthält genau eine Zeile mit:

      STADT
      alle ZE_* Mittelwerte über die Stadtbezirke
      INDEX_MITTEL  = Mittelwert der Bezirks-Indizes (index_ges)
      INDEX_AUS_ZE  = Index, berechnet aus den ZE-Mittelwerten
                      mit den jeweiligen Gewichten (Basis oder Szenario)

    Gewichte:
      - Oberkategorien: w_oepnv, w_gruen, w_ub, w_15, w_verst (Basis)
      - ÖPNV/Grün/15Min/Verst: innerhalb gleich verteilt
      - Umwelt: BEL1 : BEL2 : BEL3 = 1 : 2 : 3 (auf w_ub skaliert)
    """

    import arcpy
    from pathlib import Path

    arcpy.env.overwriteOutput = True

    # --------------------------------------------------------
    # 1. Quelle: nachhaltigkeitsindex_ges
    # --------------------------------------------------------
    ziel_folder = OUT / "nachhaltigkeitsindex_gesamt"
    ziel_gdb = ziel_folder / "nachhaltigkeitsindex_ges.gdb"
    src_tab = ziel_gdb / "nachhaltigkeitsindex_ges"

    if not arcpy.Exists(str(src_tab)):
        raise RuntimeError(f"Quelle 'nachhaltigkeitsindex_ges' nicht gefunden: {src_tab}")

    # --------------------------------------------------------
    # 2. Feldlisten (wie in build_nachhaltigkeitsindex_ges)
    # --------------------------------------------------------
    oepnv_fields = [
        "ZE_OEPNV_150",
        "ZE_OEPNV_300",
        "ZE_OEPNV_500",
        "ZE_OEPNV_750",
        "ZE_OEPNV_1000",
    ]
    gruen_fields = [
        "ZE_GRUEN_ZUGANG",
        "ZE_GRUEN_EW",
    ]
    ub_fields = [
        "ZE_UB_BEL1",
        "ZE_UB_BEL2",
        "ZE_UB_BEL3",
    ]
    min15_fields = [
        "ZE_15_ALLE",
        "ZE_15_ALLE1",
        "ZE_15_ALLE2",
    ]
    verst_fields = [
        "ZE_VERST_FLAECHE",
        "ZE_VERST_INTENSITAET",
    ]

    ze_fields = (
        oepnv_fields
        + gruen_fields
        + ub_fields
        + min15_fields
        + verst_fields
    )

    # --------------------------------------------------------
    # 3. Mittelwerte der ZE-Felder & von index_ges einmal berechnen
    #    (für alle Szenarien identisch)
    # --------------------------------------------------------
    sums = {f: 0.0 for f in ze_fields}
    counts = {f: 0 for f in ze_fields}
    sum_index = 0.0
    count_index = 0

    cursor_fields = ze_fields + ["index_ges"]

    with arcpy.da.SearchCursor(str(src_tab), cursor_fields) as cur:
        for row in cur:
            # ZE-Felder
            for i, f in enumerate(ze_fields):
                val = row[i]
                if val is None:
                    continue
                sums[f] += float(val)
                counts[f] += 1

            # index_ges
            idx_val = row[-1]
            if idx_val is not None:
                sum_index += float(idx_val)
                count_index += 1

    def mean_or_none(f):
        return None if counts[f] == 0 else sums[f] / counts[f]

    ze_means = {f: mean_or_none(f) for f in ze_fields}
    index_mean = None if count_index == 0 else sum_index / count_index
    if index_mean is not None:
        index_mean = round(index_mean, 2)

    # --------------------------------------------------------
    # 4. Hilfsfunktion: Gewichte auf Basis der Oberkategorien berechnen
    # --------------------------------------------------------
    def _build_weights(w_oepnv_loc, w_gruen_loc, w_ub_loc, w_15_loc, w_verst_loc):
        weights_pre = {}

        # ÖPNV: gleich verteilt
        if w_oepnv_loc != 0:
            w_each = w_oepnv_loc / float(len(oepnv_fields))
            for f in oepnv_fields:
                weights_pre[f] = w_each

        # Grün: gleich verteilt
        if w_gruen_loc != 0:
            w_each = w_gruen_loc / float(len(gruen_fields))
            for f in gruen_fields:
                weights_pre[f] = w_each

        # Umwelt: 1:2:3 auf w_ub_loc skaliert
        if w_ub_loc != 0:
            raw = [1.0, 2.0, 3.0]
            factor = w_ub_loc / sum(raw)  # verteilt w_ub_loc auf 1+2+3=6 Teile
            ub_raw_weights = [r * factor for r in raw]
            for f, w in zip(ub_fields, ub_raw_weights):
                weights_pre[f] = w

        # 15-Minuten-Stadt: gleich verteilt
        if w_15_loc != 0:
            w_each = w_15_loc / float(len(min15_fields))
            for f in min15_fields:
                weights_pre[f] = w_each

        # Verstädterung: gleich verteilt
        if w_verst_loc != 0:
            w_each = w_verst_loc / float(len(verst_fields))
            for f in verst_fields:
                weights_pre[f] = w_each

        # Fehlende Felder bekommen 0
        for f in ze_fields:
            weights_pre.setdefault(f, 0.0)

        total_pre = sum(weights_pre.values())
        if total_pre == 0:
            raise RuntimeError("Alle Gewichte sind 0 – bitte w_* Parameter anpassen.")

        weights = {f: w / total_pre for f, w in weights_pre.items()}
        return weights

    # --------------------------------------------------------
    # 5. Hilfsfunktion: Tabelle mit einer Stadtzeile anlegen
    # --------------------------------------------------------
    def _create_stadtbewertung_table(tab_name, weights):
        stadt_tab = ziel_gdb / tab_name
        if arcpy.Exists(str(stadt_tab)):
            arcpy.management.Delete(str(stadt_tab))

        arcpy.management.CreateTable(str(ziel_gdb), tab_name)
        print(f"✔ Tabelle '{tab_name}' erstellt: {stadt_tab}")

        # Felder: STADT + alle ZE-Mittelwerte + INDEX_MITTEL + INDEX_AUS_ZE
        arcpy.management.AddField(
            in_table=str(stadt_tab),
            field_name="STADT",
            field_type="TEXT",
            field_length=100,
        )

        for f in ze_fields:
            arcpy.management.AddField(
                in_table=str(stadt_tab),
                field_name=f,
                field_type="DOUBLE",
                field_precision=10,
                field_scale=2,
            )

        arcpy.management.AddField(
            in_table=str(stadt_tab),
            field_name="INDEX_MITTEL",
            field_type="DOUBLE",
            field_precision=10,
            field_scale=2,
        )
        arcpy.management.AddField(
            in_table=str(stadt_tab),
            field_name="INDEX_AUS_ZE",
            field_type="DOUBLE",
            field_precision=10,
            field_scale=2,
        )

        # Index aus ZE-Mittelwerten mit übergebenen Gewichten
        index_from_ze_raw = 0.0
        for f in ze_fields:
            m = ze_means[f]
            if m is None:
                continue
            index_from_ze_raw += (m / 100.0) * weights[f]
        index_from_ze = round(index_from_ze_raw * 100.0, 2)

        def r2(val):
            return None if val is None else round(val, 2)

        insert_fields = ["STADT"] + ze_fields + ["INDEX_MITTEL", "INDEX_AUS_ZE"]

        with arcpy.da.InsertCursor(str(stadt_tab), insert_fields) as icur:
            row = [stadt]
            row.extend([r2(ze_means[f]) for f in ze_fields])
            row.append(index_mean)
            row.append(index_from_ze)
            icur.insertRow(row)

        print(f"✔ Stadtbewertung '{tab_name}' berechnet.")
        print(f"   INDEX_MITTEL  = {index_mean}")
        print(f"   INDEX_AUS_ZE  = {index_from_ze}")
        return stadt_tab

    # --------------------------------------------------------
    # 6. Basistabelle (wie bisher, nur gekapselt)
    # --------------------------------------------------------
    basis_weights = _build_weights(w_oepnv, w_gruen, w_ub, w_15, w_verst)
    basis_tab = _create_stadtbewertung_table("stadtbewertung", basis_weights)

    # --------------------------------------------------------
    # 7. Szenarien: jede Oberkategorie doppelt so stark wie die anderen
    # --------------------------------------------------------
    scenarios = {
        "stadtbewertung_oepnv2": dict(w_oepnv_loc=2.0, w_gruen_loc=1.0, w_ub_loc=1.0, w_15_loc=1.0, w_verst_loc=1.0),
        "stadtbewertung_gruen2": dict(w_oepnv_loc=1.0, w_gruen_loc=2.0, w_ub_loc=1.0, w_15_loc=1.0, w_verst_loc=1.0),
        "stadtbewertung_ub2":    dict(w_oepnv_loc=1.0, w_gruen_loc=1.0, w_ub_loc=2.0, w_15_loc=1.0, w_verst_loc=1.0),
        "stadtbewertung_15min2": dict(w_oepnv_loc=1.0, w_gruen_loc=1.0, w_ub_loc=1.0, w_15_loc=2.0, w_verst_loc=1.0),
        "stadtbewertung_verst2": dict(w_oepnv_loc=1.0, w_gruen_loc=1.0, w_ub_loc=1.0, w_15_loc=1.0, w_verst_loc=2.0),
    }

    for tab_name, ws in scenarios.items():
        weights = _build_weights(**ws)
        _create_stadtbewertung_table(tab_name, weights)

    print("✔ Alle Stadtbewertungs-Szenarien erstellt.")
    print(f"→ Basis-Tabelle: {basis_tab}")
    print("→ Szenario-Tabellen liegen in derselben GDB.")

    # Rückgabe: Basis-Tabelle
    return basis_tab


build_stadtbewertung(OUT, stadt)


import arcpy, json
from pathlib import Path
import folium
from branca.element import Element
from branca.colormap import LinearColormap

arcpy.env.overwriteOutput = True

# ---------------------------------------------------
# 0. Basis-Variablen: OUT, TMP, stadtbezirke, sbzname, sbznr, stadt
# ---------------------------------------------------

sbz_fc = str(stadtbezirke)
sbzname_field = sbzname
sbznr_field   = sbznr

# ---------------------------------------------------
# 1. GDB & Ausgabepfade
# ---------------------------------------------------
NI_GDB  = OUT / "nachhaltigkeitsindex_gesamt" / "nachhaltigkeitsindex_ges.gdb"
WEB_DIR = OUT / "nachhaltigkeitsindex_gesamt" / "web"
WEB_DIR.mkdir(parents=True, exist_ok=True)

if not NI_GDB.exists():
    raise RuntimeError(f"GDB für Nachhaltigkeitsindex fehlt: {NI_GDB}")

INDEX_TABLES = [
    ("Basisindex alle gleich",   "nachhaltigkeitsindex_ges",          "index_gesamt.geojson"),
    ("ÖPNV doppelt",             "nachhaltigkeitsindex_ges_oepnv2",   "index_oepnv.geojson"),
    ("Grünflächen doppelt",      "nachhaltigkeitsindex_ges_gruen2",   "index_gruen.geojson"),
    ("Umweltbelastung doppelt",  "nachhaltigkeitsindex_ges_ub2",      "index_ub.geojson"),
    ("15-Minuten-Stadt doppelt", "nachhaltigkeitsindex_ges_15min2",   "index_15min.geojson"),
    ("Verstädterung doppelt",    "nachhaltigkeitsindex_ges_verst2",   "index_verst.geojson"),
]

def export_geojson(in_fc, out_geojson):
    """FC nach WGS84 projizieren und als GeoJSON speichern."""
    lyr = "idx_tmp_lyr"
    tmp_proj = arcpy.env.scratchGDB + "\\idx_tmp_proj_wgs84"

    if arcpy.Exists(lyr):
        arcpy.management.Delete(lyr)
    if arcpy.Exists(tmp_proj):
        arcpy.management.Delete(tmp_proj)

    arcpy.management.MakeFeatureLayer(in_fc, lyr)

    WGS84 = arcpy.SpatialReference(4326)
    arcpy.management.Project(lyr, tmp_proj, WGS84)

    arcpy.conversion.FeaturesToJSON(
        in_features=tmp_proj,
        out_json_file=out_geojson,
        format_json="FORMATTED",
        include_z_values="NO_Z_VALUES",
        include_m_values="NO_M_VALUES",
        geoJSON="GEOJSON"
    )

    arcpy.management.Delete(lyr)
    arcpy.management.Delete(tmp_proj)

# ---------------------------------------------------
# 3. Für jede Tabelle: Join + GeoJSON
# ---------------------------------------------------
gj_paths = []

for leg_name, tbl_name, gj_name in INDEX_TABLES:
    tbl_path = str(NI_GDB / tbl_name)
    if not arcpy.Exists(tbl_path):
        print(f"⚠️ Tabelle {tbl_name} nicht gefunden – Layer wird übersprungen.")
        continue

    fld_names = [f.name for f in arcpy.ListFields(tbl_path)]
    if "INDEX_GES" not in [fn.upper() for fn in fld_names]:
        raise RuntimeError(f"In Tabelle {tbl_name} fehlt das Feld 'INDEX_GES'.")

    tmp_join = arcpy.env.scratchGDB + f"\\sbz_{tbl_name}_join"
    if arcpy.Exists(tmp_join):
        arcpy.management.Delete(tmp_join)
    arcpy.management.CopyFeatures(sbz_fc, tmp_join)

    arcpy.management.JoinField(
        in_data=tmp_join,
        in_field=sbznr_field,
        join_table=tbl_path,
        join_field=sbznr_field,
        fields=["INDEX_GES"]
    )

    gj_path = WEB_DIR / gj_name
    export_geojson(tmp_join, str(gj_path))
    gj_paths.append((leg_name, gj_path))
    print(f"✅ GeoJSON erzeugt für {leg_name}: {gj_path}")

if not gj_paths:
    raise RuntimeError("Es wurden keine GeoJSONs erzeugt – fehlen Tabellen?")

# ---------------------------------------------------
# 4. Bounds aus GeoJSON bestimmen
# ---------------------------------------------------
def gj_bounds(gj):
    import math
    minx, miny, maxx, maxy = math.inf, math.inf, -math.inf, -math.inf
    def rec(c):
        nonlocal minx, miny, maxx, maxy
        if isinstance(c[0], (float, int)):
            x, y = c[0], c[1]
            minx, miny = min(minx,x), min(miny,y)
            maxx, maxy = max(maxx,x), max(maxy,y)
        else:
            for cc in c:
                rec(cc)
    def walk(g):
        t = g.get("type")
        if t == "FeatureCollection":
            for f in g["features"]:
                walk(f["geometry"])
        elif t == "Feature":
            walk(f["geometry"])
        else:
            rec(g["coordinates"])
    walk(gj)
    return [[miny, minx], [maxy, maxx]]

# ---------------------------------------------------
# 5. Folium-Karte
# ---------------------------------------------------
with open(str(gj_paths[0][1]), "r", encoding="utf-8") as f:
    sample_geo = json.load(f)

m = folium.Map(tiles=None, zoom_start=12)
m.fit_bounds(gj_bounds(sample_geo))

# Hintergrundkarte, aber NICHT in der LayerControl anzeigen
folium.TileLayer("cartodbpositron", control=False).add_to(m)

# Titel
title_html = f"""
<div style="position: fixed; top: 10px; left: 50%; transform: translateX(-50%);
            z-index: 9999; background: rgba(255,255,255,0.9); padding: 8px 12px;
            border-radius: 8px; font-family: system-ui, Segoe UI,Arial; font-size: 28px; font-weight: 600;
            box-shadow: 0 1px 6px rgba(0,0,0,0.15);">
  Nachhaltigkeitsindex – {stadt}
</div>
"""
m.get_root().html.add_child(Element(title_html))

# Feldnamen finden
props0 = sample_geo["features"][0]["properties"]
keys0 = list(props0.keys())
lm = {k.lower(): k for k in keys0}

actual_name  = lm.get(sbzname_field.lower(), sbzname_field)
actual_index = lm.get("index_ges", "INDEX_GES")

# ---------------------------------------------------
# 5a. Farbschema
# ---------------------------------------------------
base_cmap = LinearColormap(
    colors=[
        "#8b0000", "#b2182b", "#d6604d", "#f4a582",
        "#fddbc7", "#ffffbf",
        "#d9ef8b", "#a6d96a", "#66bd63", "#1a9850", "#006837"
    ],
    vmin=0, vmax=100
)
colormap = base_cmap.to_step(21)
colormap.caption = "Nachhaltigkeitsindex (0 = schlecht, 100 = gut)"
colormap.add_to(m)

# Farbbalken unten links positionieren
legend_css = """
<style>
.branca-colormap {
    position: fixed !important;
    bottom: 20px !important;
    left: 20px !important;
    z-index: 9998 !important;
}

/* Tooltip-Stil wie bei Verstädterung */
.bezirk-tooltip,
.leaflet-tooltip.bezirk-tooltip {
  background-color: #ffffff !important;
  border: 1px solid #111827 !important;
  color: #111827 !important;
  font-family: system-ui, "Segoe UI", Arial, sans-serif;
  font-size: 12px;
  font-weight: 600;
  padding: 3px 7px;
  border-radius: 4px;
  box-shadow: 0 1px 3px rgba(0,0,0,0.35);
  opacity: 1 !important;
}
.bezirk-tooltip.leaflet-tooltip-left:before,
.bezirk-tooltip.leaflet-tooltip-right:before {
  border: none !important;
}
</style>
"""
m.get_root().html.add_child(Element(legend_css))

# ---------------------------------------------------
# 5b. Rangfolgen je Layer + gemeinsame Wertbasis
# ---------------------------------------------------
geojson_cache = {}
ranking_by_layer = {}            # leg_name -> [(name, val_r2, rang)]
value_by_layer_and_name = {}     # (leg_name, name) -> val_r2

for leg_name, gj_path in gj_paths:
    with open(str(gj_path), "r", encoding="utf-8") as f:
        gj = json.load(f)
    geojson_cache[leg_name] = gj

    tmp = []
    for feat in gj.get("features", []):
        props = feat.get("properties", {})
        name = props.get(actual_name)
        val  = props.get(actual_index)
        try:
            val_r2 = round(float(val), 2)
        except (TypeError, ValueError):
            continue
        tmp.append((name, val_r2))

    tmp_sorted = sorted(tmp, key=lambda x: x[1], reverse=True)
    ranking = []
    for i, (name, val_r2) in enumerate(tmp_sorted, start=1):
        ranking.append((name, val_r2, i))
        value_by_layer_and_name[(leg_name, name)] = val_r2

    ranking_by_layer[leg_name] = ranking

# HTML-Snippets für Ranglisten, Zeilen in Bezirk-Farbe
ranking_html_inner_by_layer = {}
for leg_name, entries in ranking_by_layer.items():
    html_inner = "<b>Rangliste (Nachhaltigkeitsindex)</b><br>"
    html_inner += "<ol style='margin:4px 0 0 0; padding-left:0; list-style:none;'>"
    for name, val_r2, rank in entries:
        color = colormap(val_r2)
        html_inner += (
            f"<li style='background:{color}; margin-top:2px; "
            f"padding:2px 6px; border-radius:3px;'>"
            f"{rank}. {name}: {val_r2:.2f}</li>"
        )
    html_inner += "</ol>"
    ranking_html_inner_by_layer[leg_name] = html_inner

# ---------------------------------------------------
# 5c. Ranglisten-Box unten links
# ---------------------------------------------------
basis_name = "Basisindex alle gleich"
if basis_name in ranking_html_inner_by_layer:
    initial_leg = basis_name
else:
    initial_leg = gj_paths[0][0]

initial_ranking_html = ranking_html_inner_by_layer.get(initial_leg, "")

ranking_box_html = f"""
<div id="ranking-box" style="
    position: fixed;
    bottom: 20px;
    left: 20px;
    z-index: 9999;
    background: rgba(255,255,255,0.96);
    padding: 8px 10px;
    border-radius: 8px;
    border: 1px solid #d4d4d8;
    font-family: system-ui,'Segoe UI',Arial;
    font-size: 12px;
    color: #111827;
    overflow-y: visible;
    box-shadow: 0 1px 4px rgba(0,0,0,0.2);
">
  <div id="ranking-box-inner">{initial_ranking_html}</div>
</div>
"""
m.get_root().html.add_child(Element(ranking_box_html))

# ---------------------------------------------------
# 5d. Style- & Hilfsfunktionen (Farbe + Highlight + Label-Position)
# ---------------------------------------------------
def style_index(feature):
    v = feature["properties"].get(actual_index)
    try:
        v = float(v)
    except (TypeError, ValueError):
        v = None

    if v is None:
        color = "#bdbdbd"
    else:
        color = colormap(v)

    return {
        "fillColor": color,
        "color": "#000000",
        "weight": 0.8,
        "fillOpacity": 0.85,
    }

def highlight_style(_f):
    # nur Rand blau, Füllfarbe bleibt
    return {"weight": 3.2, "color": "#2563EB", "opacity": 1.0}

def centroid_from_geometry(geom):
    xs, ys = [], []
    def rec(c):
        if isinstance(c[0], (float, int)):
            xs.append(c[0]); ys.append(c[1])
        else:
            for cc in c:
                rec(cc)
    rec(geom["coordinates"])
    if not xs:
        return None
    return sum(xs)/len(xs), sum(ys)/len(ys)

# ---------------------------------------------------
# 6. Pro Index ein FeatureGroup-Layer
#     -> pro Feature eigener GeoJson: Tooltip (Name) + Popup (Index, Rang)
# ---------------------------------------------------
for leg_name, gj_path in gj_paths:
    gj = geojson_cache[leg_name]
    entries = ranking_by_layer.get(leg_name, [])
    rank_dict = {name: rank for (name, _val, rank) in entries}

    fg = folium.FeatureGroup(
        name=leg_name,
        overlay=False,
        show=(leg_name == basis_name)  # Basisindex beim Start sichtbar
    )

    for feat in gj.get("features", []):
        props = feat.get("properties", {})
        name  = props.get(actual_name)
        rang  = rank_dict.get(name)
        if rang is not None:
            props["Rang"] = rang
        feat["properties"] = props

        val_r2 = value_by_layer_and_name.get((leg_name, name))
        if val_r2 is None:
            continue

        # Popup-HTML in Verstädterungs-Optik
        popup_html = f"""
        <div class="vz-popup" style="font-family:system-ui,'Segoe UI',Arial;
             font-size:13px;line-height:1.35;min-width:220px;">
          <div style="font-weight:700;margin-bottom:6px;">{name}</div>
          <div>Nachhaltigkeitsindex:
             <b>{val_r2:.2f}</b></div>
          <div>Innerstädtischer Rang:
             <b>{rang}</b></div>
        </div>
        """

        # Polygon: Hover = Tooltip (Name), Klick = Popup
        folium.GeoJson(
            feat,
            style_function=style_index,
            highlight_function=highlight_style,
            tooltip=folium.Tooltip(
                name,
                sticky=False,
                class_name="bezirk-tooltip"
            ),
            popup=folium.Popup(popup_html, max_width=260)
        ).add_to(fg)

        # Label mit Index-Wert im Bezirk
        cent = centroid_from_geometry(feat.get("geometry", {}))
        if cent is not None:
            cx, cy = cent
            label_html = (
                "<div style=\"font-size:14px; font-weight:bold;"
                "color:#000000; text-shadow:0 0 4px #ffffff;\">"
                f"{val_r2:.2f}</div>"
            )
            folium.Marker(
                location=[cy, cx],
                icon=folium.DivIcon(html=label_html)
            ).add_to(fg)

    fg.add_to(m)

# LayerControl oben rechts
folium.LayerControl(collapsed=False).add_to(m)

# ---------------------------------------------------
# 7. Info-Box unten rechts zur Berechnung
# ---------------------------------------------------
info_html = """
<div id="info-nhindex" style="
    position: fixed;
    bottom: 20px;
    right: 20px;
    z-index: 9999;
    font-family: system-ui,'Segoe UI',Arial;
    font-size: 12px;
">
  <div onclick="var b=document.getElementById('info-nhindex-body');
                b.style.display = (b.style.display==='none' || b.style.display==='') ? 'block' : 'none';"
       style="background: rgba(255,255,255,0.9);
              padding: 6px 10px;
              border-radius: 8px;
              box-shadow: 0 1px 6px rgba(0,0,0,0.2);
              cursor: pointer;
              font-weight: 600;">
    Info zur Berechnung des Nachhaltigkeitsindex ▾
  </div>
  <div id="info-nhindex-body" style="
        display: none;
        margin-top: 4px;
        background: rgba(255,255,255,0.95);
        padding: 8px 10px;
        border-radius: 8px;
        box-shadow: 0 1px 6px rgba(0,0,0,0.2);
        max-width: 320px;
  ">
    <b>Grundidee</b><br>
    Für jeden Stadtbezirk werden Zielerreichungsgrade (0–100&nbsp;%) in fünf
    Themenfeldern berechnet und zu einem Nachhaltigkeitsindex (0–100) aggregiert.
    Alle Werte werden auf 0–1 normiert und mit Gewichten multipliziert.<br><br>

    <b>Oberkategorien</b><br>
    • <b>ÖPNV</b> (gleiche Teilgewichte)<br>
    &nbsp;&nbsp;&ndash; Erreichbarkeit innerhalb 150&nbsp;m, 300&nbsp;m, 500&nbsp;m,
    750&nbsp;m, 1000&nbsp;m (ZE_OEPNV_150 ... ZE_OEPNV_1000)<br><br>

    • <b>Grünflächen</b> (gleiche Teilgewichte)<br>
    &nbsp;&nbsp;&ndash; Anteil der Wohnbevölkerung mit Grünzugang (ZE_GRUEN_ZUGANG)<br>
    &nbsp;&nbsp;&ndash; Grünfläche je Einwohner/in (ZE_GRUEN_EW)<br><br>

    • <b>Umweltbelastung</b><br>
    &nbsp;&nbsp;&ndash; Einfache Belastung (ZE_UB_BEL1) Gewicht 1<br>
    &nbsp;&nbsp;&ndash; Doppelte Belastung (ZE_UB_BEL2) Gewicht 2<br>
    &nbsp;&nbsp;&ndash; Dreifache Belastung (ZE_UB_BEL3) Gewicht 3<br><br>

    • <b>15-Minuten-Stadt</b> (gleiche Teilgewichte)<br>
    &nbsp;&nbsp;&ndash; Grundversorgung (ZE_15_ALLE)<br>
    &nbsp;&nbsp;&ndash; + Zone&nbsp;1 (ZE_15_ALLE1)<br>
    &nbsp;&nbsp;&ndash; + Zone&nbsp;2 (ZE_15_ALLE2)<br><br>

    • <b>Verstädterung</b> (gleiche Teilgewichte)<br>
    &nbsp;&nbsp;&ndash; Anteil versiegelter Fläche (ZE_VERST_FLAECHE)<br>
    &nbsp;&nbsp;&ndash; Versiegelungsintensität (ZE_VERST_INTENSITAET)<br><br>

    <b>Basisszenario</b><br>
    Alle fünf Oberkategorien werden gleich gewichtet.<br><br>

    <b>Szenarien</b><br>
    In den Tabellen „ÖPNV doppelt“, „Grünflächen doppelt“,
    „Umweltbelastung doppelt“, „15-Minuten-Stadt doppelt“ und
    „Verstädterung doppelt“ ist jeweils die genannte Kategorie doppelt
    so stark gewichtet wie die übrigen. Der Index bleibt immer auf 0–100
    normiert.
  </div>
</div>
"""
m.get_root().html.add_child(Element(info_html))

# ---------------------------------------------------
# 8. JS: Rangliste an aktiven Layer koppeln
# ---------------------------------------------------
map_name = m.get_name()
import json as _json
ranking_js = _json.dumps(ranking_html_inner_by_layer)

script = """
<script>
// Python-Datenstruktur -> JS-Objekt
var rankingByLayer = {ranking_js};

// zentrale Funktion: Ranglisten-Box aktualisieren
function updateRankingBoxByLabel(labelText) {{
  var box = document.getElementById('ranking-box-inner');
  if (!box) return;
  if (!labelText) return;

  var key = labelText.trim();
  if (rankingByLayer.hasOwnProperty(key)) {{
    box.innerHTML = rankingByLayer[key];
  }}
}}

// Listener direkt an die Radio-Buttons im Layer-Control hängen
function attachLayerControlListeners() {{
  var container = document.querySelector('.leaflet-control-layers');
  if (!container) return;

  // Basis-Layer-Gruppe (Radio-Buttons)
  var baseLabels = container.querySelectorAll('.leaflet-control-layers-base label');

  baseLabels.forEach(function(label) {{
    var input = label.querySelector('input');
    if (!input) return;

    input.addEventListener('change', function() {{
      if (this.checked) {{
        var text = (label.textContent || label.innerText || "").trim();
        updateRankingBoxByLabel(text);
      }}
    }});
  }});
}}

// kurz warten, bis Leaflet das LayerControl ins DOM geschrieben hat
setTimeout(attachLayerControlListeners, 500);

// Initial: Basisindex (oder initial_leg aus Python)
updateRankingBoxByLabel("{initial_leg}");
</script>
""".format(ranking_js=ranking_js, initial_leg=initial_leg)

m.get_root().html.add_child(Element(script))



# ---------------------------------------------------
# 9. HTML speichern
# ---------------------------------------------------
HTML_OUT = WEB_DIR / "nachhaltigkeitsindex_map.html"
m.save(str(HTML_OUT))
print("✅ HTML gespeichert:", HTML_OUT)


#ausschalten in Karte
import arcpy

aprx = arcpy.mp.ArcGISProject("CURRENT")
m = aprx.activeMap

def disable_all_layers(layer_list):
    for lyr in layer_list:
        try:
            lyr.visible = False
        except:
            pass
        # falls Gruppenlayer -> rekursiv
        if lyr.isGroupLayer:
            disable_all_layers(lyr.listLayers())

disable_all_layers(m.listLayers())
print("Alle Layer (inkl. Gruppen) wurden ausgeschaltet.")

import arcpy

aprx = arcpy.mp.ArcGISProject("CURRENT")
m = aprx.activeMap

for lyr in m.listLayers():
    try:
        m.removeLayer(lyr)
        print(f"Entfernt: {lyr.name}")
    except:
        pass

print("Alle Layer aus der Karte entfernt.")




