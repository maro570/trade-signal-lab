#!/usr/bin/env python3
"""Extract UTF-8 string-table entries from every classes*.dex in an APK.
This is a lightweight triage helper, not a DEX decompiler or Ghidra replacement.
Usage: python tools/extract_dex_strings.py app.apk output_dir
"""
import os, re, struct, sys, zipfile

def uleb(data, pos):
    value = shift = 0
    while True:
        byte = data[pos]; pos += 1
        value |= (byte & 0x7f) << shift
        if byte < 0x80: return value, pos
        shift += 7

def dex_strings(data):
    if data[:4] != b"dex\n": return []
    count, offset = struct.unpack_from("<II", data, 56)
    result=[]
    for i in range(count):
        string_off=struct.unpack_from("<I",data,offset+4*i)[0]
        _,pos=uleb(data,string_off)
        end=data.find(b"\0",pos)
        if end<0: continue
        result.append(data[pos:end].decode("utf-8","replace"))
    return result

def main(apk, output):
    os.makedirs(output,exist_ok=True); hits=[]
    with zipfile.ZipFile(apk) as z:
        names=sorted(n for n in z.namelist() if re.fullmatch(r"classes\d*\.dex",n))
        for name in names:
            values=dex_strings(z.read(name))
            with open(os.path.join(output,name+".txt"),"w",encoding="utf-8") as f: f.write("\n".join(values))
            for value in values:
                if re.search(r"https?://|wss?://|websocket|candle|quote|indicator|strategy",value,re.I):
                    hits.append(f"[{name}] {value}")
    with open(os.path.join(output,"filtered_hits.txt"),"w",encoding="utf-8") as f: f.write("\n".join(sorted(set(hits))))
    print(f"DEX files: {len(names)}; extracted string entries: {sum(1 for _ in os.scandir(output) if _.name.endswith('.dex.txt'))}; triage hits: {len(hits)}")

if __name__ == "__main__":
    if len(sys.argv)!=3: raise SystemExit(__doc__)
    main(sys.argv[1],sys.argv[2])
