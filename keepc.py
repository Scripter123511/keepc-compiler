#!/usr/bin/env python3
import os, re, struct, sys

KW = {"if", "else", "while", "print", "return", "syscall", "alloc", "store8", "load8", "store64", "load64"}
TOK = re.compile(r"[ \t]*(?:(==|!=|<=|>=)|([+\-*/%()=<>{},])|([A-Za-z_]\w*)|(\d+)|(\n))")
CC = {"==": 0, "!=": 1, ">=": 10, "<": 11, ">": 12, "<=": 13}

def prep(src):
    if "{" in src:
        return "\n".join(l.lstrip() if l.lstrip().startswith("#") else l for l in src.splitlines())
    out, st = [], [0]
    for raw in src.splitlines():
        t = raw.lstrip(" \t")
        if not t or t.startswith("#"):
            continue
        ind = len(raw) - len(t)
        while ind < st[-1]:
            st.pop()
            out.append("}")
        if ind > st[-1]:
            st.append(ind)
            out[-1] = out[-1] + " {"
        out.append(t)
    while len(st) > 1:
        st.pop()
        out.append("}")
    return "\n".join(out)

def lex(s):
    s = prep(s)
    p, out = 0, []
    while p < len(s):
        if s[p] == "#":
            n = s.find("\n", p)
            p = len(s) if n < 0 else n
            continue
        m = TOK.match(s, p)
        if not m:
            if s[p] == "\r": p += 1; continue
            raise SyntaxError(f"Fout bij {s[p:p+8]!r}")
        o, y, i, d, nl = m.groups()
        out.append(("OP", o) if o else ("SYM", y) if y else ("KW" if i in KW else "ID", i) if i else ("NUM", int(d)) if d else ("NL", "\n"))
        p = m.end()
    return out + [("EOF", None)]

def imm64(r, v):
    v &= (1 << 64) - 1
    c = [0xD2800000 | (v & 0xFFFF) << 5 | r]
    for sh in (16, 32, 48):
        if (v >> sh) & 0xFFFF:
            c.append(0xF2800000 | (sh // 16) << 21 | ((v >> sh) & 0xFFFF) << 5 | r)
    return c

def print_fn():
    c = [0xD10083FF, 0x910003E9, 0xD280040A, 0x8B0A0129, 0xD280014B, 0x381FF12B, 0xD280000C, 0xEB1F001F, 0]
    c += [0xD280002C, 0xCB0003E0]
    c[8] = 0x5400000A | ((len(c) - 8) << 5)
    c.append(0xD280014D)
    lp = len(c)
    c += [0x9ACD080E, 0x9B0081CF, 0xD280060B, 0x8B0B01EF, 0x381FF12F, 0xAA0E03E0, 0xB5000000 | (((lp - (len(c) + 6)) & 0x7FFFF) << 5)]
    nn = len(c)
    c += [0, 0xD28005AB, 0x381FF12B]
    c[nn] = 0xB400000C | ((len(c) - nn) << 5)
    return c + [0x910003E2, 0xD280040A, 0x8B0A0042, 0xCB090042, 0xAA0903E1, 0xD2800020, 0xD2800808, 0xD4000001, 0x910083FF, 0xD65F03C0]

class C:
    def __init__(self, t):
        self.t, self.p, self.v, self.c, self.pc = t, 0, {}, [0, 0], []
    def pk(self): return self.t[self.p]
    def sn(self):
        while self.pk()[0] == "NL": self.p += 1
    def eat(self, k=None, x=None):
        tk = self.pk()
        if (k and tk[0] != k) or (x is not None and tk[1] != x): raise SyntaxError(f"Verwacht {(k, x)}, kreeg {tk}")
        self.p += 1
        return tk
    def args(self):
        self.eat("SYM", "("); xs = []
        if self.pk() != ("SYM", ")"):
            while True:
                self.expr(); self.c.append(0xF81F0FE0); xs.append(1)
                if self.pk() != ("SYM", ","): break
                self.eat("SYM", ",")
        self.eat("SYM", ")")
        return len(xs)
    def run(self):
        self.sn()
        while self.pk()[0] != "EOF": self.stmt(); self.sn()
        self.c += imm64(0, 0) + imm64(8, 93) + [0xD4000001]
        if self.pc:
            hs = len(self.c)
            self.c += print_fn()
            for i in self.pc: self.c[i] = 0x94000000 | ((hs - i) & 0x3FFFFFF)
        fs = max(16, (len(self.v) * 8 + 15) & ~15)
        self.c[0], self.c[1] = 0xD10003FF | (fs << 10), 0x910003FD
        return b"".join(struct.pack("<I", i) for i in self.c)
    def blk(self):
        self.sn(); self.eat("SYM", "{"); self.sn()
        while self.pk() != ("SYM", "}"): self.stmt(); self.sn()
        self.eat("SYM", "}")
    def stmt(self):
        k, x = self.pk()
        if k == "ID":
            n = self.eat("ID")[1]; self.eat("SYM", "="); self.expr()
            o = self.v.setdefault(n, len(self.v) * 8)
            self.c.append(0xF90003A0 | ((o // 8) << 10))
        elif (k, x) == ("KW", "print"):
            self.eat(); self.eat("SYM", "("); self.expr(); self.eat("SYM", ")")
            self.pc.append(len(self.c)); self.c.append(0)
        elif (k, x) == ("KW", "return"):
            self.eat(); self.expr(); self.c += imm64(8, 93) + [0xD4000001]
        elif (k, x) == ("KW", "if"):
            self.eat(); self.expr(); ej = len(self.c); self.c.append(0); self.blk(); self.sn()
            if self.pk() == ("KW", "else"):
                self.eat(); end = len(self.c); self.c.append(0)
                self.c[ej] = 0xB4000000 | ((len(self.c) - ej) << 5)
                self.blk(); self.c[end] = 0x14000000 | ((len(self.c) - end) & 0x3FFFFFF)
            else:
                self.c[ej] = 0xB4000000 | ((len(self.c) - ej) << 5)
        elif (k, x) == ("KW", "while"):
            self.eat(); lp = len(self.c); self.expr(); ex = len(self.c); self.c.append(0); self.blk()
            self.c.append(0x14000000 | ((lp - len(self.c)) & 0x3FFFFFF))
            self.c[ex] = 0xB4000000 | ((len(self.c) - ex) << 5)
        elif k == "KW" and x in ("store8", "store64", "syscall"):
            self.expr()
        else:
            raise SyntaxError(f"Onbekend: {(k, x)}")
    def expr(self):
        self.add()
        while self.pk()[0] == "OP" or self.pk() in (("SYM", "<"), ("SYM", ">")):
            op = self.eat()[1]; self.c.append(0xF81F0FE0); self.add()
            self.c += [0xF84107E1, 0xEB00003F, 0x9A9F07E0 | ((CC[op] ^ 1) << 12)]
    def add(self):
        self.mul()
        while self.pk() in (("SYM", "+"), ("SYM", "-")):
            op = self.eat()[1]; self.c.append(0xF81F0FE0); self.mul()
            self.c += [0xF84107E1, 0x8B000020 if op == "+" else 0xCB000020]
    def mul(self):
        self.fac()
        while self.pk() in (("SYM", "*"), ("SYM", "/"), ("SYM", "%")):
            op = self.eat()[1]; self.c.append(0xF81F0FE0); self.fac(); self.c.append(0xF84107E1)
            self.c += [0x9B007C20] if op == "*" else [0x9AC00C20] if op == "/" else [0x9AC00C22, 0x9B008440]
    def fac(self):
        k, x = self.pk()
        if (k, x) == ("SYM", "-"): self.eat(); self.fac(); self.c.append(0xCB0003E0)
        elif k == "NUM": self.eat(); self.c += imm64(0, x)
        elif k == "ID": self.eat(); self.c.append(0xF94003A0 | ((self.v[x] // 8) << 10))
        elif (k, x) == ("SYM", "("): self.eat(); self.expr(); self.eat("SYM", ")")
        elif k == "KW" and x in ("alloc", "load8", "load64", "store8", "store64", "syscall"):
            self.eat(); n = self.args()
            if x == "alloc":
                self.c += [0xF84107E0, 0x91003C00, 0xD344FC00, 0xD37CEC00, 0x910003E9, 0xCB000129, 0x9100013F, 0xAA0903E0]
            elif x == "load8":
                self.c += [0xF84107E0, 0x39400000]
            elif x == "load64":
                self.c += [0xF84107E0, 0xF9400000]
            elif x == "store8":
                self.c += [0xF84107E1, 0xF84107E0, 0x39000001]
            elif x == "store64":
                self.c += [0xF84107E1, 0xF84107E0, 0xF9000001]
            elif x == "syscall":
                regs = [8] + list(range(n - 1))
                for r in reversed(regs): self.c.append(0xF84107E0 | r)
                self.c.append(0xD4000001)
        else: raise SyntaxError(f"Factor: {(k, x)}")

def build(src):
    code, sb = C(lex(src)).run(), src.encode()
    ls, ss = 120 + len(code), b"\x00.text\x00.orig_src\x00.shstrtab\x00"
    so = ls + len(sb)
    sh = (so + len(ss) + 7) & ~7
    eh = struct.pack("<16sHHIQQQIHHHHHH", b"\x7fELF\x02\x01\x01" + b"\0"*9, 2, 183, 1, 0x400078, 64, sh, 0, 64, 56, 1, 64, 4, 3)
    ph = struct.pack("<IIQQQQQQ", 1, 5, 0, 0x400000, 0x400000, ls, ls, 0x10000)
    shs = (struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
         + struct.pack("<IIQQQQIIQQ", 1, 1, 6, 0x400078, 120, len(code), 0, 0, 4, 0)
         + struct.pack("<IIQQQQIIQQ", 7, 1, 0, 0, ls, len(sb), 0, 0, 1, 0)
         + struct.pack("<IIQQQQIIQQ", 17, 3, 0, 0, so, len(ss), 0, 0, 1, 0))
    return eh + ph + code + sb + ss + b"\0" * (sh - so - len(ss)) + shs

def read_src(path):
    d = open(path, "rb").read()
    sh = struct.unpack_from("<Q", d, 40)[0]
    es, en, si = struct.unpack_from("<HHH", d, 58)
    secs = [struct.unpack_from("<IIQQQQ", d, sh + i * es) for i in range(en)]
    st = d[secs[si][4]:secs[si][4] + secs[si][5]]
    for nm, _, _, _, off, sz in secs:
        if st[nm:st.index(0, nm)] == b".orig_src":
            return d[off:off + sz].decode()

a = sys.argv[1:]
if not a:
    print("keepc compiler mit license")
    sys.exit(0)
if a[0] == "--src": sys.stdout.write(read_src(a[1]))
else:
    out = a[a.index("-o") + 1] if "-o" in a else "a.out"
    open(out, "wb").write(build(open(a[0]).read()))
    os.chmod(out, 0o755)
