# SPDX-License-Identifier: BSD-3-Clause
set pagination off
set confirm off
set print thread-events off
set remotetimeout 60
python
import gdb, json, os

def reg(name):
    return int(gdb.parse_and_eval("$"+name))

def address(value):
    return f"0x{value:x}"

out = os.environ["BZIP_CAPTURE_OUT"]
ipc = os.environ["BZIP_CAPTURE_SOCKET"]
gdb.execute("target remote | socat - UNIX-CONNECT:" + ipc)
start = int(os.environ["BZIP_FALLBACK_SORT_PC"], 16)
gdb.execute("tbreak *" + address(start))
gdb.execute("continue")
if reg("pc") != start:
    raise RuntimeError("fallbackSort entry was not reached")
v = [reg(f"a{i}") for i in range(5)]
fmap, eclass, bhtab, n, verbosity = v
ra = reg("ra")
if not 10000 <= n <= 900000 or verbosity != 0:
    raise RuntimeError(f"Unexpected first fallback block {n}/{verbosity}")
regions = {"fmap": (fmap,4*n), "eclass":(eclass,4*n),
           "bhtab": (bhtab,4*((n + 63)//32+1))}
spans = sorted((base,base+size,key) for key,(base,size) in regions.items())
if any(a[1]>b[0] for a,b in zip(spans, spans[1:])):
    raise RuntimeError("Unexpected overlap among input views")
if any(base % 8 for base,size in regions.values()):
    raise RuntimeError("Misaligned ordinary call arguments")

def capture(epoch):
    directory = os.path.join(out,epoch)
    os.mkdir(directory)
    proc = gdb.selected_inferior()
    for name,(base,size) in regions.items():
        with open(os.path.join(directory,name+".bin"), "wb") as f:
            for i in range(0,size,65536):
                f.write(bytes(proc.read_memory(base+i,min(size-i,65536))))
    print(f"Captured {epoch}: {n} block bytes, {sum(sz for _,sz in regions.values())} bytes across 3 objects")

capture("before")
gdb.execute("tbreak *"+address(ra))
gdb.execute("continue")
if reg("pc") != ra:
    raise RuntimeError("fallbackSort did not return to its caller")
capture("after")
meta = dict(guest="401.bzip2", argv=json.loads(os.environ["BZIP_GUEST_ARGV"]), occurrence=1,
            entry_pc=address(start),return_pc=address(ra), nblock=n, verbosity=verbosity,
            regs=[address(x) for x in v],
            regions={key:dict(va=address(base),nbytes=size) for key,(base,size) in regions.items()})
with open(os.path.join(out,"call.json"),"w") as f:
    json.dump(meta,f,indent=2)
gdb.execute("detach")
end
quit
