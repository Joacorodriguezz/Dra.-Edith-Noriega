"""Ilustraciones 3D de tratamientos: modela y renderiza las 10 escenas con Blender (Cycles).

Uso (ver README.md de esta carpeta):
  blender -b --factory-startup -P scripts/render3d/escenas.py -- SALIDA escena[,escena] [ancho] [muestras]

Unidades: 1 = 1 cm. Cada arcada se modela con z hacia la cara oclusal; la superior se espeja en z.
Frente = -y. Por cada escena salen dos PNG: <escena>.obj.png (objetos) y <escena>.sombra.png (solo la sombra).
"""
import sys, math
import bpy, bmesh
import numpy as np
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree
try:
    import openvdb as vdb
except ImportError:
    import pyopenvdb as vdb

args = sys.argv[sys.argv.index("--") + 1:]
OUT, NAMES = args[0], args[1].split(",")
ANCHO = int(args[2]) if len(args) > 2 else 1400
MUESTRAS = int(args[3]) if len(args) > 3 else 256

# ---------------------------------------------------------------- utilidades
def lin(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return tuple(x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in c) + (1,)

def sm(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)

def smin(a, b, k):
    h = np.maximum(k - np.abs(a - b), 0) / k
    return np.minimum(a, b) - h * h * k * .25

def smax(a, b, k):
    return -smin(-a, -b, k)

def spl(t, xs, ys):
    """Interpolación cúbica suave por nodos."""
    xs, ys = np.array(xs, float), np.array(ys, float)
    m = np.gradient(ys, xs)
    t = np.clip(t, xs[0], xs[-1])
    i = np.clip(np.searchsorted(xs, t) - 1, 0, len(xs) - 2)
    h = xs[i + 1] - xs[i]
    u = (t - xs[i]) / h
    return ((2*u**3 - 3*u**2 + 1) * ys[i] + (u**3 - 2*u**2 + u) * h * m[i]
            + (-2*u**3 + 3*u**2) * ys[i + 1] + (u**3 - u**2) * h * m[i + 1])

def malla(nombre, v, f, mat, padre=None, sub=0, attr=None):
    me = bpy.data.meshes.new(nombre)
    me.from_pydata([tuple(p) for p in v], [], [tuple(q) for q in f])
    if attr is not None:
        a = me.attributes.new("k", "FLOAT", "POINT")
        a.data.foreach_set("value", np.asarray(attr, np.float32))
    bm = bmesh.new(); bm.from_mesh(me)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me); bm.free()
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    ob = bpy.data.objects.new(nombre, me)
    bpy.context.scene.collection.objects.link(ob)
    if mat: me.materials.append(mat)
    if padre: ob.parent = padre
    if sub:
        s = ob.modifiers.new("s", "SUBSURF"); s.levels = s.render_levels = sub
    return ob

def rejilla(nv, nu, cerrar=True):
    """Caras de una malla de nv anillos por nu puntos."""
    return [(i*nu + j, i*nu + (j+1) % nu, (i+1)*nu + (j+1) % nu, (i+1)*nu + j)
            for i in range(nv - 1) for j in range(nu if cerrar else nu - 1)]

def base_eje(d, ref=(0, 0, 1)):
    z = Vector(d).normalized()
    r = Vector(ref)
    if abs(z.dot(r)) > .97: r = Vector((0, 1, 0))
    x = r.cross(z).normalized()
    return Matrix((x, z.cross(x), z)).transposed()

def torno(nombre, perfil, mat, origen=(0, 0, 0), eje=(0, 0, 1), padre=None, n=72):
    """Sólido de revolución; perfil = [(altura, radio), ...]."""
    a = np.linspace(0, 2*np.pi, n, endpoint=False)
    v = [(r*math.cos(t), r*math.sin(t), z) for z, r in perfil for t in a]
    f = rejilla(len(perfil), n) + [tuple(range(n)), tuple(range((len(perfil)-1)*n, len(perfil)*n))]
    ob = malla(nombre, v, f, mat, padre)
    ob.matrix_local = Matrix.Translation(origen) @ base_eje(eje).to_4x4()
    b = ob.modifiers.new("b", "BEVEL"); b.width = .012; b.segments = 3; b.limit_method = "ANGLE"; b.angle_limit = .5
    w = ob.modifiers.new("w", "WEIGHTED_NORMAL"); w.keep_sharp = True
    return ob

def caja(nombre, dim, mat, M, padre=None, bisel=.02):
    x, y, z = (d/2 for d in dim)
    v = [(a, b, c) for a in (-x, x) for b in (-y, y) for c in (-z, z)]
    ob = malla(nombre, v, [(0,1,3,2),(4,6,7,5),(0,4,5,1),(2,3,7,6),(0,2,6,4),(1,5,7,3)], mat, padre)
    ob.matrix_local = M
    b = ob.modifiers.new("b", "BEVEL"); b.width = bisel; b.segments = 4
    w = ob.modifiers.new("w", "WEIGHTED_NORMAL")
    return ob

def alambre(nombre, pts, r, mat, padre=None, ciclico=False):
    c = bpy.data.curves.new(nombre, "CURVE"); c.dimensions = "3D"
    c.bevel_depth = r; c.bevel_resolution = 6; c.resolution_u = 16; c.use_fill_caps = True
    s = c.splines.new("BEZIER"); s.bezier_points.add(len(pts) - 1); s.use_cyclic_u = ciclico
    for b, p in zip(s.bezier_points, pts):
        b.co = p; b.handle_left_type = b.handle_right_type = "AUTO"
    ob = bpy.data.objects.new(nombre, c)
    bpy.context.scene.collection.objects.link(ob); c.materials.append(mat)
    if padre: ob.parent = padre
    return ob

def volumen(nombre, fn, lo, hi, h, mat, padre=None, attr=None):
    """Malla a partir de un campo de distancias fn(X, Y, Z)."""
    ax = [np.arange(l, u, h, dtype=np.float32) for l, u in zip(lo, hi)]
    F = fn(*np.meshgrid(*ax, indexing="ij")).astype(np.float32)
    F = np.clip(F, -4*h, 4*h)
    F[[0, -1]] = 4*h; F[:, [0, -1]] = 4*h; F[:, :, [0, -1]] = 4*h
    g = vdb.FloatGrid(4*h); g.copyFromArray(F)
    p, t, q = g.convertToPolygons(isovalue=0.0, adaptivity=0.0)
    p = np.asarray(p) * h + np.array(lo)
    ob = malla(nombre, p, [tuple(x) for x in t] + [tuple(x) for x in q], mat, padre,
               attr=attr(p) if attr else None)
    s = ob.modifiers.new("sm", "SMOOTH"); s.factor = .5; s.iterations = 4
    return ob

# ---------------------------------------------------------------- materiales
def mat_base(nombre, color=(.8, .8, .8, 1), **kw):
    m = bpy.data.materials.new(nombre); m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = color
    for k, v in kw.items():
        b.inputs[k.replace("_", " ")].default_value = v
    return m, m.node_tree, b

def rampa(nt, b, paradas, fuente=None):
    a = nt.nodes.new("ShaderNodeAttribute"); a.attribute_name = "k"
    r = nt.nodes.new("ShaderNodeValToRGB"); e = r.color_ramp.elements
    while len(e) < len(paradas): e.new(.5)
    for el, (p, c) in zip(e, paradas): el.position = p; el.color = c
    nt.links.new(a.outputs["Fac"], r.inputs[0]); nt.links.new(r.outputs[0], b.inputs["Base Color"])
    return r

def relieve(nt, b, escala, fuerza, dist=.02):
    c = nt.nodes.new("ShaderNodeTexCoord"); n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = escala; n.inputs["Detail"].default_value = 3
    u = nt.nodes.new("ShaderNodeBump"); u.inputs["Strength"].default_value = fuerza; u.inputs["Distance"].default_value = dist
    nt.links.new(c.outputs["Object"], n.inputs["Vector"]); nt.links.new(n.outputs[0], u.inputs["Height"])
    nt.links.new(u.outputs[0], b.inputs["Normal"])

def materiales():
    M = {}
    def diente(nombre, cuello, medio, borde):
        m, nt, b = mat_base(nombre, Roughness=.2, Subsurface_Weight=.35, Subsurface_Scale=.12,
                            Coat_Weight=.5, Coat_Roughness=.06)
        b.inputs["Subsurface Radius"].default_value = (1, .75, .5)
        rampa(nt, b, [(.0, lin(cuello)), (.38, lin(medio)), (1, lin(borde))])
        relieve(nt, b, 5, .12, .03)
        return m
    M["diente"] = diente("diente", "#f5e8cf", "#fdf8ee", "#fdfbf8")
    M["amarillo"] = diente("amarillo", "#ecd3a0", "#f6e6bd", "#f8edd2")
    M["blanco"] = diente("blanco", "#fbf8f0", "#ffffff", "#fbfdff")
    m, nt, b = mat_base("encia", Roughness=.33, Subsurface_Weight=.4, Subsurface_Scale=.16,
                        Coat_Weight=.35, Coat_Roughness=.12)
    b.inputs["Subsurface Radius"].default_value = (1, .32, .24)
    rampa(nt, b, [(0, lin("#dc7378")), (.55, lin("#e98d8e")), (1, lin("#f4aeaa"))])
    relieve(nt, b, 9, .16, .04)
    M["encia"] = m
    m, nt, b = mat_base("hueso", lin("#f0e3cb"), Roughness=.48, Subsurface_Weight=.3, Subsurface_Scale=.12)
    relieve(nt, b, 4, .22, .05); M["hueso"] = m
    M["acero"] = mat_base("acero", lin("#d3d8e0"), Metallic=1, Roughness=.17)[0]
    M["titanio"] = mat_base("titanio", lin("#b4bac6"), Metallic=1, Roughness=.27)[0]
    M["oro"] = mat_base("oro", lin("#e3bd74"), Metallic=1, Roughness=.24)[0]
    M["espejo"] = mat_base("espejo", (.96, .97, 1, 1), Metallic=1, Roughness=.01)[0]
    M["blancoP"] = mat_base("blancoP", lin("#f7f8fc"), Roughness=.22, Coat_Weight=.6)[0]
    M["indigo"] = mat_base("indigo", lin("#4f39fd"), Roughness=.25, Coat_Weight=.6)[0]
    M["aqua"] = mat_base("aqua", lin("#12cfcb"), Roughness=.3, Coat_Weight=.5, Subsurface_Weight=.2, Subsurface_Scale=.08)[0]
    M["acrilico"] = mat_base("acrilico", lin("#22d6d0"), Roughness=.12, Coat_Weight=.8, Transmission_Weight=.35,
                             IOR=1.45, Subsurface_Weight=.3, Subsurface_Scale=.2)[0]
    M["disco"] = mat_base("disco", lin("#12cfcb"), Roughness=.25, Coat_Weight=.6,
                          Emission_Color=lin("#12cfcb"), Emission_Strength=.35)[0]
    m, nt, b = mat_base("luz", Emission_Color=lin("#5ff5ee"), Emission_Strength=7)
    M["luz"] = m
    M["nervio"] = mat_base("nervio", lin("#ffc02e"), Roughness=.3, Coat_Weight=.5, Emission_Color=lin("#ffb000"), Emission_Strength=.3)[0]
    M["chispa"] = mat_base("chispa", lin("#ffffff"), Roughness=.2, Coat_Weight=.5,
                           Emission_Color=lin("#c9fffb"), Emission_Strength=.7)[0]
    # alineador: plástico fino; casi transparente de frente y con brillo en los bordes
    m = bpy.data.materials.new("alineador"); m.use_nodes = True; nt = m.node_tree; nt.nodes.clear()
    o = nt.nodes.new("ShaderNodeOutputMaterial"); mx = nt.nodes.new("ShaderNodeMixShader")
    t = nt.nodes.new("ShaderNodeBsdfTransparent"); t.inputs[0].default_value = (.93, .985, 1, 1)
    g = nt.nodes.new("ShaderNodeBsdfPrincipled"); g.inputs["Base Color"].default_value = lin("#d8f4ff")
    g.inputs["Roughness"].default_value = .06; g.inputs["Coat Weight"].default_value = 1
    lw = nt.nodes.new("ShaderNodeLayerWeight"); lw.inputs[0].default_value = .35
    mr = nt.nodes.new("ShaderNodeMapRange"); mr.inputs[3].default_value = .07; mr.inputs[4].default_value = .75
    nt.links.new(lw.outputs["Facing"], mr.inputs[0]); nt.links.new(mr.outputs[0], mx.inputs[0])
    nt.links.new(t.outputs[0], mx.inputs[1]); nt.links.new(g.outputs[0], mx.inputs[2]); nt.links.new(mx.outputs[0], o.inputs[0])
    M["alineador"] = m
    # halo: resplandor que se apaga hacia el borde
    m = bpy.data.materials.new("halo"); m.use_nodes = True; nt = m.node_tree; nt.nodes.clear()
    o = nt.nodes.new("ShaderNodeOutputMaterial"); mx = nt.nodes.new("ShaderNodeMixShader")
    t = nt.nodes.new("ShaderNodeBsdfTransparent"); e = nt.nodes.new("ShaderNodeEmission")
    e.inputs[0].default_value = lin("#8ffcf5"); e.inputs[1].default_value = 1.6
    lw = nt.nodes.new("ShaderNodeLayerWeight"); lw.inputs[0].default_value = .5
    mm = nt.nodes.new("ShaderNodeMath"); mm.operation = "SUBTRACT"; mm.inputs[0].default_value = 1
    pw = nt.nodes.new("ShaderNodeMath"); pw.operation = "POWER"; pw.inputs[1].default_value = 3.2
    ml = nt.nodes.new("ShaderNodeMath"); ml.operation = "MULTIPLY"; ml.inputs[1].default_value = .6
    nt.links.new(lw.outputs["Facing"], mm.inputs[1]); nt.links.new(mm.outputs[0], pw.inputs[0])
    nt.links.new(pw.outputs[0], ml.inputs[0]); nt.links.new(ml.outputs[0], mx.inputs[0])
    nt.links.new(t.outputs[0], mx.inputs[1]); nt.links.new(e.outputs[0], mx.inputs[2]); nt.links.new(mx.outputs[0], o.inputs[0])
    M["halo"] = m
    return M

# ---------------------------------------------------------------- dientes
# tipo, ancho, profundidad, alto de corona
SUP = [("i", .88, .70, 1.0), ("i", .70, .62, .90), ("c", .78, .80, 1.0), ("p", .71, .92, .82), ("p", .69, .92, .78), ("m", 1.03, 1.08, .74), ("m", .97, 1.06, .70)]
INF = [("i", .56, .60, .84), ("i", .61, .62, .85), ("c", .70, .76, .98), ("p", .71, .80, .84), ("p", .73, .84, .79), ("m", 1.10, 1.02, .75), ("m", 1.04, 1.0, .71)]
CUELLO = {"i": .76, "c": .76, "p": .78, "m": .86}

def corona(tipo, W, D, H, mes):
    """Diente en ejes locales: x mesiodistal, y hacia afuera, z hacia el borde. mes = signo de x hacia la línea media."""
    nu = 64
    a = np.linspace(0, 2*np.pi, nu, endpoint=False)
    ca, sa = np.cos(a), np.sin(a)
    V, K = [], []
    nw, w2, d2 = CUELLO[tipo], W*.497, D/2
    ancho = lambda t: w2 * (nw + (1-nw) * sm(t/.68)) * (1 - .05*sm((t-.75)/.25)) if t > 0 else w2*nw*(1 + .3*t)
    def anillo(x, y, z, t):
        V.extend(zip(x, y, z)); K.extend([t]*nu)
    se = lambda c, n: np.sign(c) * np.abs(c)**(2/n)
    if tipo in "ic":
        fac = lambda t: d2*spl(t, [-1, 0, .3, .7, 1], [.55, .80, .93, .84, .60])
        lin_ = lambda t: d2*spl(t, [-1, 0, .18, .55, 1], [-.55, -.82, -.86, -.32, .22])
        r = (fac(1.) - lin_(1.)) / 2
        filas = [(t, 0, t*H*(1 - r/H) if t > 0 else t*.7) for t in np.concatenate([np.linspace(-1, 0, 8)[:-1], np.linspace(0, 1, 30)])]
        filas += [(1., al, H - r + r*math.sin(al)) for al in np.linspace(0, np.pi/2, 9)[1:]]
        for t, al, z in filas:
            f, l, w = fac(t), lin_(t), ancho(t)
            q = r*(1 - math.cos(al))
            h = max((f - l)/2 - q, .002); w = w - q
            x = w*se(ca, 2.7); y = (f + l)/2 + h*se(sa, 2.3)
            p = x/w2; k = float(sm((t - .3)/.7))
            dist = (p*mes < 0)
            if tipo == "c":
                caida = H*.26*((p*p + .03)**.7 - .03**.7)*k*np.where(dist, 1.15, .95)
                y = y + .05*(1 - np.clip(np.abs(p), 0, 1)**1.5)*(sa > 0)*sa*float(sm(t/.4))
            else:
                caida = H*np.where(dist, .13, .06)*np.abs(p)**4*k
                y = y - .012*(sa > 0)*sa*k*np.cos(p*7.5)          # surcos de desarrollo, apenas marcados
            anillo(x, y, z - caida, max(t, 0))
    else:
        z0 = H*.55
        prof = lambda t: d2*spl(t, [-1, 0, .45, 1], [.62, .86, 1, .95])
        n = 2.7 if tipo == "p" else 3.1
        for z in np.concatenate([np.linspace(-.7, 0, 8)[:-1], np.linspace(0, z0, 16)]):
            t = z/z0 if z > 0 else z/.7
            anillo(ancho(t)*se(ca, n), prof(t)*se(sa, n), np.full(nu, z), max(z, 0)/H)
        W1, D1 = ancho(1.), prof(1.)
        cus = [(0, .52, 1.0), (0, -.50, .82)] if tipo == "p" else [(.46, .50, 1), (-.46, .50, 1), (.44, -.50, .9), (-.44, -.50, .9)]
        for al in np.linspace(0, np.pi/2, 34)[1:]:
            s = max(math.cos(al)**(2/2.7), .004); zz = math.sin(al)**(2/2.7)
            p, q = s*se(ca, n), s*se(sa, n)
            rel = sum(k*np.exp(-(((p-u)/.36)**2 + ((q-v)/.36)**2)) for u, v, k in cus)
            surco = .30*np.exp(-(q/.13)**2)*(1 - np.abs(p)**4) + (.22*np.exp(-(p/.12)**2)*(1 - np.abs(q)**4) if tipo == "m" else 0)
            z = z0 + (H*.86 - z0)*zz + (.19*rel - .16*surco)*H*sm((1-s)/.45)
            anillo(W1*p, D1*q, z, .72)
    n = len(V)//nu
    V = np.array(V)
    return V, rejilla(n, nu) + [tuple(range(nu)), tuple(range((n-1)*nu, n*nu))], np.array(K)

# ---------------------------------------------------------------- arcada
class Arcada:
    def __init__(s, M, sup, mats=None, paladar=False, encia="encia", fondo=1.15):
        s.M, s.sup, s.paladar, s.fondo = M, sup, paladar, fondo
        s.A, s.B = (2.86, 4.55) if sup else (2.62, 4.22)
        ph = np.linspace(-np.pi/2, np.pi/2, 1400)
        c = np.stack([s.A*np.sin(ph), -s.B*np.cos(ph)], 1)
        ext = np.linspace(.01, .28, 20)
        c = np.concatenate([np.stack([-s.A + 0*ext, ext], 1)[::-1], c, np.stack([s.A + 0*ext, ext], 1)])
        L = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(c, axis=0), axis=1))])
        s.S, s.C = L - L[-1]/2, c
        tg = np.gradient(c, s.S, axis=0); s.T = tg/np.linalg.norm(tg, axis=1)[:, None]
        s.N = np.stack([s.T[:, 1], -s.T[:, 0]], 1)
        s.o = bpy.data.objects.new("arcada", None); bpy.context.scene.collection.objects.link(s.o)
        if sup: s.o.scale = (1, 1, -1)
        s.d = []                                             # (s, tipo, W, D, H, z del cuello)
        for lado in (-1, 1):
            x = 0
            for i, (t, W, D, H) in enumerate(SUP if sup else INF):
                s.d.append((lado*(x + W/2), t, W, D, H, -.10*(1 - min(i, 4)/4)))
                x += W
        s.d.sort(); s.dientes = []
        for i, (sx, t, W, D, H, zc) in enumerate(s.d):
            P, T, N = s.marco(sx)
            v, f, k = corona(t, W, D, H, -np.sign(sx))
            inc = {"i": .14 if sup else .05, "c": .06}.get(t, -.04)     # inclinación hacia afuera
            y, z = v[:, 1]*math.cos(inc) + v[:, 2]*math.sin(inc), v[:, 2]*math.cos(inc) - v[:, 1]*math.sin(inc)
            w = np.stack([P[0] + v[:, 0]*T[0] + y*N[0], P[1] + v[:, 0]*T[1] + y*N[1], z + zc], 1)
            s.dientes.append(malla("diente", w, f, M[mats(i) if mats else "diente"], s.o, 1, k))
        s.encia = s._encia(M[encia])
        s.o.location = (0, 0, 0)

    def marco(s, x):
        f = lambda a: np.array([np.interp(x, s.S, a[:, 0]), np.interp(x, s.S, a[:, 1])])
        t = f(s.T); t /= np.linalg.norm(t)
        return f(s.C), t, np.array([t[1], -t[0]])

    def param(s, X, Y):
        """Para cada punto del plano: posición a lo largo de la arcada, distancia y si está adentro."""
        p = np.stack([X.ravel(), Y.ravel()], 1).astype(np.float32); C = s.C[::2].astype(np.float32)
        idx = np.concatenate([np.argmin(((q[:, None] - C[None])**2).sum(2), 1) for q in np.array_split(p, 40)])*2
        r = p - s.C[idx]
        sx = s.S[idx] + (r*s.T[idx]).sum(1)
        return sx.reshape(X.shape), np.linalg.norm(r, axis=1).reshape(X.shape), ((r*s.N[idx]).sum(1) < 0).reshape(X.shape)

    def perfil(s, sx):
        """Altura del margen gingival y espesor junto al diente, según la posición."""
        c = np.array([d[0] for d in s.d]); W = np.array([d[2] for d in s.d])
        b = np.concatenate([c - W/2, [c[-1] + W[-1]/2]])
        i = np.clip(np.searchsorted(b, sx) - 1, 0, len(c) - 1)
        v = np.clip((sx - c[i])/(W[i]/2), -1.25, 1.25); av = np.abs(v)
        zc = np.interp(sx, c, [d[5] for d in s.d])
        pap = np.interp(np.abs(sx), [0, 2, 3.5, 5.5], [.40, .36, .24, .17] if s.sup else [.33, .32, .22, .16])
        fuera = sm((np.abs(sx) - b[-1])/.25)
        top = zc + .06 + pap*np.minimum(av, 1)**2.5*(1 - fuera) - .05*fuera
        rb = np.interp(sx, c, [d[3]/2*{"i": .84, "c": .84}.get(d[1], .90) for d in s.d])
        e = rb*(1 - np.clip(av*.82, 0, .98)**2.6)**(1/2.6)
        return top, smax(e + .075, rb*.66, .1)

    def _encia(s, mat):
        lo, hi, h = (-4.0, -5.7, -s.fondo - .7), (4.0, 1.5, .62), .036
        ax = [np.arange(l, u, h, dtype=np.float32) for l, u in zip(lo, hi)]
        X2, Y2 = np.meshgrid(ax[0], ax[1], indexing="ij")
        sx, d, den = s.param(X2, Y2); top, T = s.perfil(sx)
        def f(X, Y, Z):
            tp, t0, dd = top[..., None], T[..., None], d[..., None]
            prof = sm((tp - .1 - Z)/1.0)
            t = t0*(1 - prof) + (.60)*prof + .05*np.sin(np.pi*np.clip((tp - Z)/.7, 0, 1))
            t = t - .075*sm((Z - tp + .16)/.16)
            F = smax(dd - t, Z - tp, .07)
            if s.paladar:
                adentro = np.where(den, d, -d)[..., None]
                z_p = -.12 - .85*sm((adentro - .25)/1.5) + .035*np.sin(Y*7 + np.abs(X)*1.6)*sm((-Y - 1.9)/.6)*sm((adentro - .5)/.4)
                pal = smax(smax(Z - z_p, -adentro, .1), Y - .55, .25)
                F = smin(F, pal, .3)
            return smax(F, -Z - s.fondo - (.3 if s.paladar else 0), .42)
        def tono(p):
            q, _, _ = s.param(p[:, 0], p[:, 1]); tp, _ = s.perfil(q)
            return 1 - np.clip((tp - p[:, 2])/.9, 0, 1)
        return volumen("encia", f, lo, hi, h, mat, s.o, tono)

    def cara(s, i, k=.5, ob=None, ds=0, z=None):
        """Punto y normal de la cara externa del diente i (o de otro objeto), en ejes de la arcada."""
        sx, t, W, D, H, zc = s.d[i]; P, T, N = s.marco(sx + ds)
        ob = ob or s.dientes[i]
        bv = BVHTree.FromObject(ob, bpy.context.evaluated_depsgraph_get())
        o = Vector((*(P + N*2.2), zc + H*k if z is None else z))
        loc, n, _, _ = bv.ray_cast(o, Vector((*-N, 0)))
        if n.dot(Vector((*N, 0))) < 0: n = -n
        return loc, n.normalized(), Vector((*T, 0))

    def brackets(s, r=(1, 13), liga="aqua"):
        M, pts = s.M, []
        for i in range(*r):
            tipo = s.d[i][1]
            loc, n, t = s.cara(i, .47 if tipo in "ic" else .5)
            x = (t - n*t.dot(n)).normalized(); z = n.cross(x)
            if z.z < 0: z = -z
            R = Matrix((x, n, z)).transposed().to_4x4()
            en = lambda a, b, c: Matrix.Translation(loc) @ R @ Matrix.Translation((a, b, c))
            e = .86 if s.d[i][2] < .65 else 1
            caja("base", (.40*e, .09, .40*e), M["acero"], en(0, .015, 0), s.o, .035)
            if tipo == "m":
                caja("tubo", (.46, .17, .24), M["acero"], en(0, .12, 0), s.o, .05)
            else:
                caja("cuerpo", (.30*e, .07, .15), M["acero"], en(0, .075, 0), s.o, .012)
                for a in (-1, 1):
                    for c in (-1, 1):
                        caja("aleta", (.115*e, .15, .125), M["acero"], en(a*.10*e, .13, c*.108), s.o, .03)
                g = [en(.182*e*math.copysign(abs(math.cos(q))**.6, math.cos(q)), .115, .188*math.copysign(abs(math.sin(q))**.6, math.sin(q))).translation
                     for q in np.linspace(0, 2*np.pi, 16, endpoint=False)]
                alambre("liga", g, .024, M[liga], s.o, True)
            pts.append(en(0, .12, 0).translation)
        pr, ul = pts[0] - (pts[1] - pts[0]).normalized()*.36, pts[-1] + (pts[-1] - pts[-2]).normalized()*.36
        alambre("arco", [pr, *pts, ul], .027, M["acero"], s.o)

    def mundo(s, p):
        bpy.context.view_layer.update()
        return s.o.matrix_world @ Vector(p)

def abrir(o, grados):
    """Rota la arcada inferior alrededor de la articulación."""
    o.matrix_world = Matrix.Translation((0, 3.0, 2.6)) @ Matrix.Rotation(math.radians(grados), 4, "X") @ Matrix.Translation((0, -3.0, -2.6)) @ o.matrix_world
    bpy.context.view_layer.update()

SEP = 1.46   # distancia entre cuellos con la boca cerrada
def boca(M, ap=0, paladar=True, **k):
    u = Arcada(M, True, paladar=paladar, **{a[4:]: v for a, v in k.items() if a.startswith("sup_")})
    l = Arcada(M, False, **{a[4:]: v for a, v in k.items() if a.startswith("inf_")})
    u.o.location = (0, 0, SEP); bpy.context.view_layer.update()
    if ap: abrir(l.o, ap)
    return u, l

# ---------------------------------------------------------------- hueso (ATM y cirugía)
def elip(X, Y, Z, c, r):
    k = np.sqrt(((X-c[0])/r[0])**2 + ((Y-c[1])/r[1])**2 + ((Z-c[2])/r[2])**2)
    return (k - 1)*min(r)

def capsula(X, Y, Z, a, b, r1, r2):
    a, b = np.array(a, float), np.array(b, float); d = b - a
    h = np.clip(((X-a[0])*d[0] + (Y-a[1])*d[1] + (Z-a[2])*d[2])/d.dot(d), 0, 1)
    return np.sqrt((X-a[0]-h*d[0])**2 + (Y-a[1]-h*d[1])**2 + (Z-a[2]-h*d[2])**2) - (r1 + (r2-r1)*h)

def poligono(P, Q, pts):
    d = np.full(P.shape, 1e9, np.float32); s = np.ones(P.shape, np.float32)
    for (x1, y1), (x0, y0) in zip(pts, pts[-1:] + pts[:-1]):
        ex, ey = x0-x1, y0-y1; wx, wy = P-x1, Q-y1
        t = np.clip((wx*ex + wy*ey)/(ex*ex + ey*ey), 0, 1)
        d = np.minimum(d, (wx-ex*t)**2 + (wy-ey*t)**2)
        c = np.stack([Q >= y1, Q < y0, ex*wy > ey*wx]); s = np.where(c.all(0) | (~c).all(0), -s, s)
    return s*np.sqrt(d)

CONDILO = (3.12, 3.0, 2.72)
RAMA = [(.6, -1.8), (1.4, -1.86), (1.95, -1.76), (2.4, -1.5), (2.7, -1.1), (2.86, -.55), (2.95, .4), (3.12, 1.6), (3.2, 2.5), (2.8, 2.5), (2.6, 1.95), (2.15, 1.55), (1.65, 1.75), (1.4, 2.3), (1.12, 2.55), (.9, 2.2), (.85, 1.0), (.72, .1), (.55, -.5)]

def mandibula(M, l, corte=False):
    lo, hi, h = (-4.3, -5.7, -2.9), (4.3, 4.1, 3.6), (.042 if corte else .055)
    ax = [np.arange(a, b, h, dtype=np.float32) for a, b in zip(lo, hi)]
    X2, Y2 = np.meshgrid(ax[0], ax[1], indexing="ij"); _, d, _ = l.param(X2, Y2)
    Yr, Zr = np.meshgrid(ax[1], ax[2], indexing="ij"); dr = poligono(Yr, Zr, RAMA)
    def f(X, Y, Z):
        aX = np.abs(X); dd = d[..., None]
        cuerpo = np.sqrt(np.maximum(dd/.57, 0)**2 + ((Z + 1.36)/.74)**2)*.57 - .57
        rama = smax(dr[None] - .05, np.abs(aX - (2.74 + .10*(Z + 1))) - .17 - .08*sm((-Z)/1.5), .22)
        F = smin(cuerpo, rama, .55)
        F = smin(F, elip(X, Y, Z, (0, -4.40, -1.82), (.80, .40, .32)), .3)
        F = smin(F, elip(aX, Y, Z, CONDILO, (.52, .33, .33)), .25)
        F = smin(F, elip(X, Y, Z, (0, -4.68, -1.84), (.78, .26, .24)), .3)                        # mentón
        F = smax(F, -elip(aX, Y, Z, (2.15, -3.05, -1.42), (.17, .17, .13)), .06)                    # agujero mentoniano
        if corte: F = smax(F, .075 - np.abs(Y + .05 - .22*(Z + 1.2)), .03)                          # osteotomía mandibular
        return F
    return volumen("mandibula", f, lo, hi, h, M["hueso"], l.o)

def craneo(M, u, tope=None, corte=False):
    """Cráneo simplificado. tope = altura a la que se secciona (como un modelo de estudio); corte = osteotomía Le Fort I."""
    h = .042 if corte else (.055 if tope else .07)
    lo, hi = (-4.9, -5.9, 2.0), (4.9, 9.0, 11.6)
    if tope: hi = (4.9, 5.4, tope + .3)
    ax = [np.arange(a, b, h, dtype=np.float32) for a, b in zip(lo, hi)]
    X2, Y2 = np.meshgrid(ax[0], ax[1], indexing="ij"); _, d, den = u.param(X2, Y2)
    ds = np.where(den, -d, d)
    def f(X, Y, Z):
        aX = np.abs(X)
        F = smax(smax(ds[..., None] - .52 + .30*sm((Z - 2.5)/1.2), np.abs(Z - 3.05) - .75, .35), Y - .3, .3)   # maxilar
        F = smin(F, elip(X, Y, Z, (0, -1.7, 4.5), (2.55, 2.45, 1.75)), .5)
        F = smin(F, capsula(aX, Y, Z, (2.35, -2.3, 3.95), (3.3, -1.1, 4.05), .62, .46), .45)        # pómulo
        F = smin(F, capsula(aX, Y, Z, (3.3, -1.1, 4.05), (3.68, .6, 3.9), .40, .25), .3)            # arco cigomático
        F = smin(F, capsula(aX, Y, Z, (3.68, .6, 3.9), (3.55, 2.3, 3.72), .25, .30), .25)
        F = smin(F, capsula(aX, Y, Z, (3.2, -1.3, 4.3), (2.95, -1.75, 6.3), .40, .36), .35)         # borde de la órbita
        F = smin(F, capsula(aX, Y, Z, (2.9, -1.8, 6.4), (.45, -3.3, 6.55), .42, .46), .5)
        F = smin(F, elip(X, Y, Z, (0, 3.0, 7.25), (4.05, 5.5, 3.95)), .9)                           # bóveda
        F = smin(F, elip(aX, Y, Z, (3.05, 3.0, 3.85), (.82, 1.5, .90)), .5)                         # temporal
        F = smin(F, capsula(aX, Y, Z, (2.8, 2.12, 3.3), (3.5, 2.12, 3.35), .34, .30), .3)           # eminencia articular
        F = smin(F, capsula(aX, Y, Z, (3.0, 4.35, 3.6), (3.0, 4.15, 2.65), .50, .30), .4)           # mastoides
        F = smin(F, capsula(X, Y, Z, (0, -3.35, 6.3), (0, -4.35, 5.05), .42, .30), .4)              # huesos nasales
        F = smax(F, -elip(aX, Y, Z, (1.68, -3.35, 5.32), (1.08, 2.1, .95)), .25)                    # órbita
        F = smax(F, -elip(aX, Y, Z, (.34, -4.4, 4.15), (.46, 1.7, .80)), .15)                       # abertura nasal
        F = smin(F, capsula(X, Y, Z, (0, -4.3, 3.28), (0, -4.95, 3.36), .20, .07), .2)              # espina nasal
        F = smax(F, -elip(aX, Y, Z, CONDILO, (.95, .56, .58)), .12)                                 # fosa articular
        F = smax(F, -elip(aX, Y, Z, (3.85, 3.92, 3.62), (.45, .19, .21)), .08)                      # conducto auditivo
        if corte: F = np.where(Y < .9, smax(F, .05 - np.abs(Z - 3.32 + .05*(Y + 3)), .03), F)
        if tope: F = smax(F, Z - tope, .12)
        return F
    return volumen("craneo", f, lo, hi, h, M["hueso"])

def disco(M, l):
    c = CONDILO
    def f(X, Y, Z):
        aX = np.abs(X)
        return smax(smax(elip(aX, Y, Z, c, (.69, .49, .50)), -elip(aX, Y, Z, c, (.55, .36, .355)), .05), c[2] + .07 - Z, .08)
    return volumen("disco", f, (-4.2, 2.2, 2.4), (4.2, 3.8, 3.5), .03, M["disco"], l.o)

# ---------------------------------------------------------------- instrumental
def pieza_mano(M, punta, dirv, largo=4.6, luz=True):
    """Pieza de mano del láser: fibra, cánula de acero y cuerpo blanco con anillo de marca."""
    d = Vector(dirv).normalized(); p = Vector(punta) + d*.10
    torno("fibra", [(0, .03), (.02, .045), (.34, .045)], M["luz"], p, d)
    torno("canula", [(.30, .06), (.75, .075), (1.15, .13), (1.3, .2)], M["acero"], p, d)
    torno("cuerpo", [(1.28, .2), (1.36, .25), (1.7, .30), (2.2, .32), (2.3, .32)], M["blancoP"], p, d)
    torno("anillo", [(2.3, .335), (2.52, .335)], M["indigo"], p, d)
    torno("mango", [(2.52, .32), (3.4, .305), (largo - .35, .27), (largo - .1, .24), (largo, .16)], M["blancoP"], p, d)
    torno("boton", [(0, .11), (.05, .105), (.06, .08)], M["aqua"], p + d*2.95 + base_eje(d).col[0]*0 + CAM["up"]*.0 + (CAM["to"] - d*CAM["to"].dot(d)).normalized()*.30,
          CAM["to"] - d*CAM["to"].dot(d))
    if luz:
        for r in (.16, .42):
            v, f = esfera(r); malla("halo", v + np.array(punta), f, M["halo"])
        L = bpy.data.lights.new("l", "POINT"); L.energy = 9; L.color = lin("#4ff3ec")[:3]; L.shadow_soft_size = .08
        o = bpy.data.objects.new("l", L); o.location = Vector(punta) + d*.28 + CAM["to"]*.2
        bpy.context.scene.collection.objects.link(o)

def esfera(r, n=48):
    a = np.linspace(0, 2*np.pi, n, endpoint=False)
    b = np.linspace(.001, np.pi - .001, n//2)
    return np.array([(r*math.sin(t)*math.cos(p), r*math.sin(t)*math.sin(p), r*math.cos(t)) for t in b for p in a]), rejilla(n//2, n)

def estrella(M, c, r):
    """Destello de cuatro puntas, como la estrella de la marca."""
    a = np.linspace(0, 2*np.pi, 64, endpoint=False)
    rad = r/(np.abs(np.cos(a))**.55 + np.abs(np.sin(a))**.55)**(1/.55)
    rad = np.maximum(rad, r*.06)
    v = [(s*q*math.cos(t), s*q*math.sin(t), z) for s, z in ((.02, .16*r), (.5, .09*r), (1, 0), (.5, -.09*r), (.02, -.16*r)) for q, t in zip(rad, a)]
    ob = malla("estrella", v, rejilla(5, 64) + [tuple(range(64)), tuple(range(256, 320))], M["chispa"])
    ob.matrix_world = Matrix.Translation(c) @ Matrix((CAM["right"], CAM["up"], CAM["to"])).transposed().to_4x4()

def tornillo_cabeza(M, p, n, padre, r=.115):
    torno("cabeza", [(0, r), (.05, r), (.085, r*.75), (.09, r*.35), (.04, r*.3)], M["titanio"], p, n, padre, 32)

def placa(M, arc, puntos, padre):
    """Miniplaca: aros unidos por barras, apoyados sobre la superficie. puntos = [(posición, normal)]."""
    for (p, n) in puntos:
        torno("aro", [(-.03, .19), (.055, .19), (.055, .10), (-.03, .10)], M["oro"], p, n, padre, 40)
        tornillo_cabeza(M, p + n*.03, n, padre)
    for (p, n), (q, m) in zip(puntos, puntos[1:]):
        x = (q - p); k = (n + m).normalized(); L = x.length; x.normalize(); y = k.cross(x).normalized(); k = x.cross(y)
        caja("barra", (max(L - .30, .06), .13, .075), M["oro"], Matrix.Translation((p + q)/2 + k*.012) @ Matrix((x, y, k)).transposed().to_4x4(), padre, .02)

# ---------------------------------------------------------------- escenas
CAM = {}
def camara(az, el, lente=75):
    a, e = math.radians(az), math.radians(el)
    to = Vector((math.sin(a)*math.cos(e), -math.cos(a)*math.cos(e), math.sin(e)))
    right = Vector((math.cos(a), math.sin(a), 0)); up = to.cross(right)
    CAM.update(to=to, right=right, up=up, lente=lente)

def e_brackets(M):
    camara(-32, 7)
    u, l = boca(M, 13); u.brackets(); l.brackets()

def e_general(M):
    camara(-24, 9)
    u, l = boca(M, 3)
    loc, n, _ = l.cara(8, .75); c = l.mundo(loc) + CAM["to"]*.75 + CAM["right"]*.35 - CAM["up"]*.15
    mira = (CAM["to"]*.80 + CAM["right"]*-.32 + CAM["up"]*.42).normalized()
    mango = (CAM["right"]*.80 - CAM["up"]*.42 + CAM["to"]*.30).normalized()
    torno("marco", [(-.10, .50), (-.08, .60), (.03, .62), (.05, .60), (.05, .565), (.02, .56)], M["acero"], c, mira, n=96)
    torno("espejo", [(.0, .56), (.028, .56)], M["espejo"], c, mira, n=96)
    b = c - mira*.04 + (mango - mira*mango.dot(mira)).normalized()*.58
    torno("vastago", [(0, .06), (.3, .065), (1.3, .075), (1.45, .13)], M["acero"], b, mango)
    pf = [(1.45, .13), (1.55, .165)]
    for i in range(16): z = 1.6 + i*.085; pf += [(z, .17), (z + .02, .15), (z + .045, .15), (z + .065, .17)]
    torno("mango", pf + [(3.05, .17), (4.3, .16), (4.42, .12), (4.45, .05)], M["acero"], b, mango)
    torno("banda", [(3.2, .178), (3.42, .178)], M["aqua"], b, mango)

def e_alineador(M):
    camara(-32, 9)
    u, l = boca(M, 17)
    dg = bpy.context.evaluated_depsgraph_get(); V, F, n = [], [], 0
    for o in l.dientes:
        me = o.evaluated_get(dg).to_mesh(); v = np.array([x.co + x.normal*.045 for x in me.vertices])
        V.append(v); F += [tuple(i + n for i in p.vertices) for p in me.polygons]; n += len(v)
    a = malla("alineador", np.concatenate(V), F, M["alineador"], l.o)
    r = a.modifiers.new("r", "REMESH"); r.mode = "VOXEL"; r.voxel_size = .035; r.use_smooth_shade = True
    s = a.modifiers.new("s", "SMOOTH"); s.iterations = 7; s.factor = .5
    bpy.context.view_layer.update()
    me = bpy.data.meshes.new_from_object(a.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    a.modifiers.clear(); a.data = me
    bm = bmesh.new(); bm.from_mesh(me)
    bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=(0, 0, .16), plane_no=(0, 0, 1), clear_inner=True)
    bm.to_mesh(me); bm.free(); me.materials.clear(); me.materials.append(M["alineador"])
    t = a.modifiers.new("t", "SOLIDIFY"); t.thickness = .03
    a.location = (0, 0, .62)

def e_implante(M):
    camara(-28, 14, 85)
    ang, alto = 96, 420
    th = np.linspace(0, 2*np.pi, ang, endpoint=False); zs = np.linspace(-3.1, 0, alto); v = []
    for z in zs:
        c = float(sm((z + 3.1)/.55)); r0 = (.40 + .20*sm((z + 3.1)/2.2))*(.55 + .45*c)
        f = (z/.27 - th/(2*np.pi)) % 1
        hilo = np.clip(1 - np.abs(f - .5)/.34, 0, 1)**.8*.13*c*(1 - sm((z + .42)/.1))
        corte = .10*sm((-2.1 - z)/.5)*np.maximum(np.cos(3*th + z*1.2), 0)**6
        r = r0 + hilo - corte
        v += list(zip(r*np.cos(th), r*np.sin(th), np.full(ang, z)))
    malla("tornillo", v, rejilla(alto, ang) + [tuple(range(ang)), tuple(range((alto-1)*ang, alto*ang))], M["titanio"])
    torno("cuello", [(-.36, .60), (-.32, .625), (-.02, .625), (.02, .60), (.02, .36), (-.2, .34)], M["acero"])
    torno("hexa", [(-.2, .30), (.10, .30), (.16, .26)], M["titanio"], n=6)
    torno("pilar", [(.52, .27), (.70, .27), (.72, .40), (.92, .60), (1.06, .60), (1.12, .50), (2.05, .33), (2.12, .28), (2.12, .14), (1.9, .13)], M["oro"], n=96)
    vv, ff, k = corona("m", 1.52, 1.50, 1.38, 1); vv = vv[64*7:]; k = k[64*7:]
    n = len(vv)//64
    o = malla("corona", vv, rejilla(n, 64) + [tuple(range(64)), tuple(range((n-1)*64, n*64))], M["diente"], None, 2, k*.8 + .25)
    o.location = (0, 0, 2.38); o.rotation_euler = (0, 0, .5)

def e_ortopedia(M):
    camara(-14, 52, 80)
    u = Arcada(M, True, paladar=True); u.o.scale = (1, 1, 1)
    lo, hi, h = (-3.4, -5.0, -1.7), (3.4, .9, .7), .034
    ax = [np.arange(a, b, h, dtype=np.float32) for a, b in zip(lo, hi)]
    X2, Y2 = np.meshgrid(ax[0], ax[1], indexing="ij"); sx, d, den = u.param(X2, Y2); ad = np.where(den, d, -d)[..., None]
    _, T = u.perfil(sx); T = T[..., None]
    def f(X, Y, Z):
        zp = -.12 - .85*sm((ad - .25)/1.5)
        F = smax(np.abs(Z - zp - .09) - .13, T + .02 - ad, .1)
        F = smax(F, Y + .15 - .5*np.exp(-(X/1.6)**2)*-1, .14)
        F = smax(F, .035 - np.abs(X), .06)                                       # corte de expansión
        return F
    volumen("placa", f, lo, hi, h, M["acrilico"], u.o)
    zt = -.71; y0 = -2.35
    caja("tornillo", (.62, .42, .26), M["acero"], Matrix.Translation((0, y0, zt)), u.o, .05)
    torno("eje", [(-.16, .13), (.16, .13)], M["oro"], (0, y0, zt + .12), (0, 1, 0), u.o)
    for k in (-.31, .31): alambre("guia", [(-.62, y0 + k, zt + .02), (0, y0 + k, zt + .02), (.62, y0 + k, zt + .02)], .045, M["acero"], u.o)
    # arco vestibular con ansas a la altura de los caninos
    pts = []
    for i in range(5, 9):
        loc, n, t = u.cara(i, .55); pts.append(loc + n*.035)
    def ansa(i, sg):
        loc, n, t = u.cara(i, .5); t = t*sg
        g, _, _ = u.cara(i, 0, u.encia, z=-.28)
        base = loc + n*.06
        return [base - t*.26 + Vector((0, 0, .05)), base - t*.24 + Vector((0, 0, -.25)), Vector((base.x, base.y, -.42)) + n*.14,
                base + t*.24 + Vector((0, 0, -.25)), base + t*.36 + Vector((0, 0, .32))]
    def cruce(i, sg):
        """Paso del alambre entre canino y premolar hacia la placa."""
        x = u.d[i][0] + sg*u.d[i][2]/2; P, _, N = u.marco(x); H = u.d[i][4]
        return [Vector((*(P + N*.10), H*.93)), Vector((*(P - N*.35), H*.72)), Vector((*(P - N*.75), -.12)), Vector((*(P - N*1.0), -.30))]
    izq = [*ansa(4, -1), *cruce(4, -1)][::-1]; der = [*ansa(9, 1), *cruce(9, 1)]
    alambre("arco", [*izq, *pts, *der], .036, M["acero"], u.o)
    # ganchos sobre los primeros molares
    for i, sg in ((1, -1), (12, 1)):
        loc, n, t = u.cara(i, .42); up = Vector((0, 0, 1)); W = u.d[i][2]; pp = []
        for q in (-1, 1):
            P, _, N = u.marco(u.d[i][0] + q*W/2); H = u.d[i][4]
            c = [Vector((*(P - N*.95), -.18)), Vector((*(P - N*.55), .52)), Vector((*(P + N*.05), H*.98)), Vector((*(P + N*.48), .42))]
            c += [loc + t*q*W*.36 + n*.06 - up*.20, loc + t*q*W*.22 + n*.10 + up*.05]
            pp += c if q < 0 else c[::-1]
        alambre("gancho", pp, .034, M["acero"], u.o)

def e_laser(M):
    camara(-30, 8)
    u, l = boca(M, 5)
    loc, n, _ = u.cara(6, 0, u.encia, z=-.14, ds=.2)
    p = u.mundo(loc)
    pieza_mano(M, p, CAM["right"]*.72 + CAM["up"]*.60 + CAM["to"]*.42)

def e_blanqueamiento(M):
    camara(-10, 6)
    f = lambda i: "blanco" if i <= 6 else "amarillo"
    u, l = boca(M, 4, sup_mats=f, inf_mats=f)
    loc, n, _ = u.cara(7, .55); p = u.mundo(loc)
    pieza_mano(M, p, CAM["right"]*.80 - CAM["up"]*.40 + CAM["to"]*.50)
    for i, k, r, a, b in ((5, .4, .62, -.1, .15), (3, .7, .40, -.15, -.1), (6, .9, .30, 0, -.15)):
        loc, _, _ = u.cara(i, k); estrella(M, u.mundo(loc) + CAM["to"]*.7 + CAM["right"]*a + CAM["up"]*b, r)

def aros(M, radios):
    c = Vector((-CONDILO[0], CONDILO[1], CONDILO[2])) + CAM["to"]*2.4 + CAM["up"]*.12
    R = Matrix((CAM["right"], CAM["up"], CAM["to"])).transposed()
    for r, g in radios:
        alambre("aro", [c + R @ Vector((r*math.cos(t), r*math.sin(t), 0)) for t in np.linspace(0, 2*np.pi, 16, endpoint=False)], g, M["disco"], None, True)

def e_atm(M):
    camara(-72, 5)
    u, l = boca(M, 0, paladar=False); mandibula(M, l); craneo(M, u, 4.42); disco(M, l); abrir(l.o, 7)
    aros(M, ((1.02, .035), (1.28, .022)))

def e_trigemino(M):
    """Las tres ramas del trigémino, dibujadas sobre el hueso para que se vean (en la realidad corren en parte por dentro)."""
    camara(-66, 4)
    u, l = boca(M, 0, paladar=False); md = mandibula(M, l); cr = craneo(M, u); disco(M, l); abrir(l.o, 4)
    dg = bpy.context.evaluated_depsgraph_get(); bvs = []
    for o in (md, cr, u.encia, l.encia):
        ev = o.evaluated_get(dg); me = ev.to_mesh(); mw = o.matrix_world
        bvs.append(BVHTree.FromPolygons([mw @ v.co for v in me.vertices], [tuple(p.vertices) for p in me.polygons]))
    def nervio(pts, r0, r1):
        t = np.linspace(0, len(pts) - 1, 14*(len(pts) - 1)); P = np.array(pts, float)
        y, z = (spl(t, range(len(pts)), P[:, k]) for k in (0, 1)); x = []
        for a, b in zip(y, z):
            h = [q[0].x for q in (bv.ray_cast(Vector((-9, a, b)), Vector((1, 0, 0))) for bv in bvs) if q[0]]
            x.append(max(min(h), -9) if h else (x[-1] if x else -3.5))
        x = np.array(x); n = len(x)
        x = np.array([x[max(0, i-3):i+4].min() for i in range(n)])                                 # siempre por fuera del hueso
        x = np.convolve(np.pad(x, 4, "edge"), np.ones(9)/9, "valid") - .05
        o = alambre("nervio", list(zip(x, y, z)), 1, M["nervio"])
        for i, b in enumerate(o.data.splines[0].bezier_points): b.radius = r0 + (r1 - r0)*i/(n - 1)
    G = (1.75, 4.75)
    for pts, a, b in (
        ([G, (.6, 5.6), (-.5, 6.45), (-1.7, 7.0), (-2.2, 7.9)], .105, .045), ([(-.5, 6.45), (-.9, 7.3), (-1.0, 8.2)], .07, .035),      # V1
        ([G, (.5, 4.75), (-.8, 4.35), (-2.1, 3.95), (-3.2, 3.55)], .11, .05), ([(-2.1, 3.95), (-2.6, 3.4), (-2.9, 2.75)], .06, .03),
        ([(-.8, 4.35), (-1.2, 3.5), (-1.4, 2.7)], .06, .03),                                                                          # V2
        ([G, (1.75, 3.4), (1.9, 1.9), (1.75, .4), (1.0, -.75), (-.5, -1.3), (-2.0, -1.5), (-3.0, -1.55)], .12, .055),
        ([(1.0, -.75), (.1, -.55), (-.9, -.45)], .06, .03), ([(-2.0, -1.5), (-2.6, -1.0), (-3.0, -.6)], .05, .03)):                    # V3
        nervio(pts, a, b)
    h = [q[0].x for q in (bv.ray_cast(Vector((-9, *G)), Vector((1, 0, 0))) for bv in bvs) if q[0]]
    v, fc = esfera(1); malla("ganglio", v*np.array((.16, .34, .24)) + np.array((min(h) - .05, *G)), fc, M["nervio"])

def e_quirurgica(M):
    camara(-42, 6)
    u, l = boca(M, 0, paladar=False); md = mandibula(M, l, True); cr = craneo(M, u, 4.42, True); u.brackets(); l.brackets()
    bpy.context.view_layer.update(); dg = bpy.context.evaluated_depsgraph_get()
    def sobre(ob, pts):
        bv = BVHTree.FromObject(ob, dg); r = []
        for q, dr in pts:
            loc, n, _, _ = bv.ray_cast(Vector(q), Vector(dr))
            if loc is None: print("SIN APOYO", q); continue
            r.append((loc, n if n.dot(Vector(dr)) < 0 else -n))
        return r
    # placa recta que cruza el corte mandibular
    placa(M, l, sobre(md, [((-6, y, z), (1, 0, 0)) for y, z in ((-.98, -1.36), (-.45, -1.31), (.36, -1.24), (.88, -1.18))]), l.o)
    # placas en L que cruzan el corte Le Fort I: junto a la nariz y en el pilar del pómulo
    for sg in (-1, 1):
        f = lambda x, y, z: ((sg*x*2.2, y*2.2, z), Vector((-sg*x, -y, 0)).normalized())
        placa(M, u, sobre(cr, [f(1.75, -3.6, 2.93), f(1.22, -3.8, 2.93), f(1.22, -3.8, 3.74)]), None)
        placa(M, u, sobre(cr, [f(2.45, -1.75, 2.93), f(2.45, -2.45, 2.93), f(2.45, -2.45, 3.74)]), None)

# ---------------------------------------------------------------- luz, cámara y render
def estudio(nombre):
    sc = bpy.context.scene; sc.render.engine = "CYCLES"; cy = sc.cycles
    p = bpy.context.preferences.addons["cycles"].preferences
    for tipo in ("OPTIX", "CUDA"):
        try:
            p.compute_device_type = tipo; p.get_devices()
            if any(d.type == tipo for d in p.devices):
                for d in p.devices: d.use = d.type == tipo
                cy.device = "GPU"; break
        except TypeError: pass
    cy.use_denoising = True; cy.denoiser = "OPENIMAGEDENOISE"; cy.denoising_use_gpu = True
    cy.adaptive_threshold = .012; cy.transparent_max_bounces = 24; cy.max_bounces = 10; cy.sample_clamp_indirect = 6
    w = bpy.data.worlds.new("w"); sc.world = w; w.use_nodes = True; nt = w.node_tree
    tc = nt.nodes.new("ShaderNodeTexCoord"); sp = nt.nodes.new("ShaderNodeSeparateXYZ"); r = nt.nodes.new("ShaderNodeValToRGB")
    mr = nt.nodes.new("ShaderNodeMapRange"); mr.inputs[1].default_value = -1
    e = r.color_ramp.elements; e.new(.46); e.new(.6)
    for el, (q, c) in zip(e, [(0, (.80, .77, .82, 1)), (.44, (.42, .43, .52, 1)), (.60, (.76, .80, .88, 1)), (1, (1, 1, 1, 1))]): el.position = q; el.color = c
    bg = nt.nodes["Background"]; bg.inputs[1].default_value = .55
    nt.links.new(tc.outputs["Generated"], sp.inputs[0]); nt.links.new(sp.outputs[2], mr.inputs[0])
    nt.links.new(mr.outputs[0], r.inputs[0]); nt.links.new(r.outputs[0], bg.inputs[0])
    # encuadre automático
    bpy.context.view_layer.update(); dg = bpy.context.evaluated_depsgraph_get(); co = []
    for o in sc.objects:
        if o.type in ("MESH", "CURVE"):
            ev = o.evaluated_get(dg); me = ev.to_mesh(); n = len(me.vertices)
            a = np.empty(n*3); me.vertices.foreach_get("co", a); a = a.reshape(-1, 3)[::max(1, n//400)]
            mw = np.array(ev.matrix_world); co.append(a @ mw[:3, :3].T + mw[:3, 3]); ev.to_mesh_clear()
    co = np.concatenate(co); cen = (co.min(0) + co.max(0))/2
    sc.render.resolution_x = ANCHO if nombre != "implante" else int(ANCHO*.62)
    sc.render.resolution_y = int(ANCHO*.78) if nombre != "implante" else int(ANCHO*1.02)
    cd = bpy.data.cameras.new("c"); cd.lens = CAM["lente"]; cam = bpy.data.objects.new("c", cd); sc.collection.objects.link(cam); sc.camera = cam
    R = Matrix((CAM["right"], CAM["up"], CAM["to"])).transposed(); cam.matrix_world = Matrix.Translation(Vector(cen) + CAM["to"]*20) @ R.to_4x4()
    bpy.context.view_layer.update()
    pos, _ = cam.camera_fit_coords(bpy.context.evaluated_depsgraph_get(), co.ravel().tolist())
    dist = (pos - Vector(cen)).dot(CAM["to"])
    cam.location = pos + CAM["to"]*dist*.13 - CAM["up"]*.22
    # luces: ventana principal, relleno, contraluz y una tira para los brillos
    tam = float(np.linalg.norm(co.max(0) - co.min(0)))/9.5; c = Vector(cen)
    def area(d, ex, ey, en, col=(1, 1, 1)):
        L = bpy.data.lights.new("a", "AREA"); L.shape = "RECTANGLE"; L.size, L.size_y = ex*tam, ey*tam; L.energy = en*tam*tam; L.color = col
        o = bpy.data.objects.new("a", L); v = CAM["right"]*d[0] + Vector((0, 0, 1))*d[1] + CAM["to"]*d[2]
        o.matrix_world = Matrix.Translation(c + v*tam) @ base_eje(v).to_4x4(); sc.collection.objects.link(o); o.visible_camera = False
    area((-6, 8, 6), 6, 6, 1150, (1, .97, .93)); area((8, 3, 6), 5, 7, 300, (.90, .94, 1))
    area((4, 6, -8), 7, 3, 700, (.88, .93, 1)); area((-1.5, 1.2, 11), 9, 1.2, 120)
    sc.view_settings.view_transform = "Khronos PBR Neutral"; sc.view_settings.exposure = .2
    sc.render.film_transparent = True; sc.render.image_settings.color_mode = "RGBA"
    cy.samples = MUESTRAS; sc.render.filepath = f"{OUT}/{nombre}.obj.png"; bpy.ops.render.render(write_still=True)
    # segunda pasada: solo la sombra
    for o in sc.objects: o.visible_camera = False
    z = co[:, 2].min() - (.1 if nombre != "implante" else .25)
    v = [(-60, -60, z), (60, -60, z), (60, 60, z), (-60, 60, z)]
    pl = malla("piso", v, [(0, 1, 2, 3)], None); pl.is_shadow_catcher = True
    sc.render.resolution_percentage = 50; cy.samples = 64
    sc.render.filepath = f"{OUT}/{nombre}.sombra.png"; bpy.ops.render.render(write_still=True)

for nombre in NAMES:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    globals()["e_" + nombre](materiales()); estudio(nombre); print("LISTO", nombre, flush=True)
