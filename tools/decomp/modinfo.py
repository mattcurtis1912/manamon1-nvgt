"""Module-level information and type helpers for the decompiler."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import asreader  # noqa: E402

VALUE_TYPES = {'string', 'vector'}
PRIM_TOKENS = {
    'ttVoid': 'void', 'ttInt': 'int', 'ttInt8': 'int8', 'ttInt16': 'int16', 'ttInt64': 'int64',
    'ttUInt': 'uint', 'ttUInt8': 'uint8', 'ttUInt16': 'uint16', 'ttUInt64': 'uint64',
    'ttFloat': 'float', 'ttDouble': 'double', 'ttBool': 'bool', 'ttQuestion': '?',
}


class ModInfo:
    def __init__(self, path):
        m = asreader.load(path)
        self.m = m
        self.r = m['reader']
        self.enums = {e.name: e for e in m['enums']}
        self.classes = {c.name: c for c in m['classes']}
        self.funcdefs = {f.name: f for f in m['funcdefs']}
        self.ufuncs = m['used_functions']
        self.ustrings = m['used_strings']
        self.uglobals = m['used_globals']
        self.utypes = m['used_types']
        self.utypeids = m['used_typeids']
        self.uprops = m['used_objprops']
        # property type lookup for script classes: (class, name) -> DataType
        self.prop_types = {}
        for c in m['classes']:
            for (nm, dt, fl) in c.properties:
                self.prop_types[(c.name, nm)] = dt
        # map script functions (Function objects from the module) by identity to signature
        self.module_funcs = [f for f in self.r.functions]

    # ---------- type helpers ----------
    def is_enum(self, dt):
        return dt is not None and dt.token == 'ttIdentifier' and dt.obj is not None and dt.obj.name in self.enums

    def is_obj(self, dt):
        return dt is not None and dt.token == 'ttIdentifier' and not self.is_enum(dt)

    def is_value_obj(self, dt):
        return self.is_obj(dt) and not dt.handle and dt.obj.name in VALUE_TYPES

    def is_funcdef(self, dt):
        return self.is_obj(dt) and dt.obj is not None and (dt.obj.name in self.funcdefs or dt.obj.kind == 'c')

    def stack_size(self, dt):
        if dt.token == 'ttQuestion':
            return 2
        if dt.ref:
            return 1
        if self.is_obj(dt):
            return 1
        if dt.token in ('ttInt64', 'ttUInt64', 'ttDouble'):
            return 2
        return 1

    def returns_on_stack(self, f):
        rt = f.ret
        return rt is not None and not rt.ref and self.is_obj(rt) and not rt.handle and rt.obj.name in VALUE_TYPES

    def returns_in_objreg(self, f):
        rt = f.ret
        return rt is not None and not rt.ref and self.is_obj(rt) and not self.returns_on_stack(f)

    def type_name(self, dt, decl=False):
        """AngelScript type text for a DataType."""
        if dt is None:
            return 'void'
        if dt.token == 'ttIdentifier':
            base = self.objtype_name(dt.obj)
        else:
            base = PRIM_TOKENS.get(dt.token, dt.token)
        s = base
        if dt.handle:
            if dt.handle_to_const:
                s = 'const ' + s
            s += '@'
            if dt.readonly:
                s += ' const'
        elif dt.readonly:
            s = 'const ' + s
        if dt.ref:
            s += '&'
        return s

    def objtype_name(self, ot):
        if ot is None:
            return '?'
        if ot.kind == 'a':
            subs = []
            for st in ot.subtypes:
                if isinstance(st, str):
                    subs.append(st)
                else:
                    subs.append(self.type_name(st))
            return '%s<%s>' % (ot.name, ','.join(subs))
        if ot.kind == 'c':
            return '%s::%s' % (self.objtype_name(ot.sub), ot.name)
        if ot.kind == 'l':
            return '$list'
        import ir
        return (ot.ns + '::' if ot.ns else '') + ir.rn(str(ot.name))

    def base_type(self, dt):
        """Type name of a value of this datatype without reference (keeps handle)."""
        if dt is None:
            return None
        if dt.token == 'ttIdentifier':
            n = self.objtype_name(dt.obj)
            if self.is_enum(dt):
                return n
            return n + ('@' if dt.handle or not (dt.obj.name in VALUE_TYPES) else '')
        return PRIM_TOKENS.get(dt.token, dt.token)

    def objvar_type(self, ot):
        """Declared type of an object variable slot holding objtype ot."""
        n = self.objtype_name(ot)
        if ot is not None and ot.kind != 'l' and ot.name not in VALUE_TYPES:
            return n + '@'
        return n
