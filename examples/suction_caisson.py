"""Suction caisson installation, lab scale: jacked phase then suction-assisted
phase.

    abaqus cae noGUI=examples/suction_caisson.py

An introduction to the problem. A large penetration, a thin skirt that the
soil has to flow around, two phases with different driving mechanisms, and a
choice of formulation and sector representation.

    FLD_SECTOR=wedge     1-element width wedge slice (default)
    FLD_SECTOR=quarter   90-degree quarter model
    FLD_METHOD=cel       Eulerian soil (default)
    FLD_METHOD=ale       Lagrangian soil with adaptive mesh domain
    FLD_CASE=S           standard: jacked then suction-assisted (default)
    FLD_CASE=J           jacked only (reference)
    FLD_CASE=S2          as S with twice the suction
    FLD_SUBMIT=1         submit the analysis jobs (default: 0 / False, builds
                         the model and deck for inspection without solving)

Papers for the next step (seepage, installation state, cyclic response)
are listed in examples/suction_caisson.md.

Geometry
--------
::

           y
           ^            . - .                   caisson radius   R
           |        .         .                 skirt length     L
           |      .   +-----+   .               wall thickness   t
           |     .    |     |    .              lid at z = 0 initially
           +-----.----|-----|----.-----> x      soil: radius 5R, depth 4L
                 .    |  o  |    .
                  .   +-----+   .               o = axis
                    .         .
                        . - .

Symmetry & kinematics:
- `wedge` (default): narrow sector (e.g. 5 deg) with 1 element across width and
  tangential symmetry (u2 = 0) in a cylindrical datum CSYS on both radial cut faces.
- `quarter`: 90-deg quarter model (x >= 0, y >= 0) with Cartesian symmetry on x = 0 and y = 0.
- `Rigid Body`: caisson skirt and lid are governed by an assembly-level `*Rigid Body`
  constraint tied to `CaissonRP` at the lid center, with transverse/rotational DOFs guided.

Mesh architecture:
- 4 radial zones: core plug (biased inward), inner/outer skirt bands (uniform fine R +- 5t),
  and far outer soil (biased outward).
- 3 depth layers: void domain (CEL), penetration zone (uniform fine), and deep subsoil (biased).
- 100% structured 8-node hex mesh (EC3D8R / C3D8R).

The two phases
--------------
**Phase 1, jacked.** The caisson is pushed down at a constant rate to
`jack_depth`, as in a displacement-controlled laboratory installation.

**Phase 2, suction.** Water is pumped out of the caisson, so the pressure inside
drops by `delta_p` relative to ambient. That does two things in reality:

  (a) a net downward force on the lid of ``delta_p * pi * R^2``;
  (b) an upward seepage gradient through the soil plug, which loosens the plug,
      reduces the tip resistance at the skirt and reduces inner skirt friction.

**This model captures (a) and NOT (b).** Effect (b) requires a coupled
pore-fluid analysis (`*Soils, consolidation` in Standard, or a hydro-mechanically
coupled VUMAT in Explicit -- see `constitutive/` for one). Ignoring it means this
model *over-predicts* the suction required, because the real mechanism that makes
suction installation work is exactly the part that has been left out.

That limitation is stated here, in the log, and in the README, because a suction
caisson model that silently omits seepage is the single most common way to get a
plausible-looking and completely wrong installation curve.

Cases
-----
J    jacked only, to full depth                       -- the reference resistance
S    jacked to `jack_depth`, then suction to full depth (standard)
S2   as S with twice the suction                      -- shows the load path, not
                                                         a different resistance
"""

from __future__ import print_function

import math
import os
import sys

def _find_repo_root():
    candidates = []
    if '__file__' in globals() and globals()['__file__']:
        candidates.append(globals()['__file__'])
    try:
        f = sys._getframe().f_code.co_filename
        if f:
            candidates.append(f)
    except Exception:
        pass
    try:
        import traceback
        for frame in traceback.extract_stack():
            fn = frame[0] if isinstance(frame, tuple) else getattr(frame, 'filename', '')
            if fn:
                candidates.append(fn)
    except Exception:
        pass
    for arg in sys.argv:
        if arg:
            candidates.append(arg)
    env_repo = os.environ.get('FLD_REPO')
    if env_repo:
        candidates.append(env_repo)
    candidates.append(os.getcwd())
    candidates.append(r'C:\building\fe-large-displacement')

    for cand in candidates:
        if not cand:
            continue
        cand_path = os.path.abspath(cand)
        d = cand_path if os.path.isdir(cand_path) else os.path.dirname(cand_path)
        for _ in range(8):
            if os.path.isdir(os.path.join(d, 'lib', 'fldlib')):
                return d
            parent = os.path.dirname(d)
            if parent == d:
                break
            d = parent

    raise ImportError(
        'Could not locate the fe-large-displacement repository root (containing lib/fldlib). '
        'Please set the FLD_REPO environment variable to the repository root directory.')


_ROOT = _find_repo_root()
_HERE = os.path.join(_ROOT, 'examples')

for _p in [os.path.join(_ROOT, 'lib'), os.path.join(_ROOT, 'examples')]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

from abaqus import mdb                                          # noqa: E402
from abaqusConstants import (THREE_D, DEFORMABLE_BODY, EULERIAN, ON, OFF,
                             C3D8R, EC3D8R, HEX, STRUCTURED, SWEEP, EXPLICIT,
                             MIDDLE_SURFACE, FROM_SECTION, UNIFORM, CARTESIAN,
                             CYLINDRICAL, XYPLANE, XZPLANE, YZPLANE,
                             UNIFORM as UNI, COUNTERCLOCKWISE,
                             FINER, DELETE, SUPPRESS, GEOMETRY,
                             SINGLE)                            # noqa: E402
import interaction                                              # noqa: E402
import mesh                                                     # noqa: E402
import regionToolset                                            # noqa: E402
import step                                                     # noqa: E402

from fldlib import (config, report, jobs, steps, materials, contact, ale, cel,
                    inpedit, subroutines)                       # noqa: E402
from common import runner                                       # noqa: E402
from postproc import energy                                     # noqa: E402


STUDY = 'suction_caisson'
CASES = ['S', 'J', 'S2']

CASE_DOC = {
    'S': 'jacked to jack_depth, then suction-assisted (standard)',
    'J': 'jacked to full depth (reference)',
    'S2': 'as S with twice the suction',
}


def make_params():
    P = config.Params(STUDY)

    # -- sector / slice representation
    P.add('sector', 'wedge', '-', 'wedge (1-element width slice) | quarter (90-deg quarter model)',
          choices=('wedge', 'quarter'))
    P.add('wedge_angle', 5.0, 'deg', 'subtended angle for wedge sector (when sector=wedge)')
    P.add('n_circ_elem', 1, '-', 'circumferential elements for wedge (1 = 1-element width)')

    # -- caisson (lab scale)
    P.add('r_caisson', 0.100, 'm', 'caisson outer radius')
    P.add('l_skirt', 0.150, 'm', 'skirt length')
    P.add('t_wall', 0.002, 'm', 'skirt wall thickness')
    P.add('t_lid', 0.005, 'm', 'lid thickness')

    # -- soil domain
    P.add('r_soil_mult', 5.0, '-', 'soil radius / caisson radius')
    P.add('d_soil_mult', 4.0, '-', 'soil depth / skirt length')
    P.add('void_mult', 0.8, '-', 'void above the surface / skirt length (CEL)')

    # -- installation
    P.add('method', 'cel', '-', 'cel | ale (Eulerian vs ALE formulation)', choices=('ale', 'cel'))
    P.add('case', 'S', '-', 'S (jacked then suction, standard) | J (jacked only) | S2 (2x suction)', choices=('S', 'J', 'S2'))
    P.add('jack_depth', 0.045, 'm', 'depth reached in the jacked phase')
    P.add('final_depth', 0.140, 'm', 'total target penetration')
    P.add('ind_vel', 0.20, 'm/s', 'penetration rate (scaled; check ALLKE)')
    P.add('delta_p', 20.0e3, 'Pa', 'suction (underpressure) in phase 2')
    P.add('ramp_frac', 0.05, '-', 'SMOOTH STEP ramp fraction')

    # -- mesh
    P.add('seed_fine', 0.0040, 'm', 'element size near the skirt')
    P.add('seed_coarse', 0.020, 'm', 'element size at the domain boundary')

    # -- soil
    P.add('soil_model', 'mc', '-', 'elastic | mc | dp | umat',
          choices=('elastic', 'mc', 'dp', 'umat'))
    P.add('soil_e', 20.0e6, 'Pa', 'Young modulus')
    P.add('soil_nu', 0.30, '-', 'Poisson ratio')
    P.add('soil_rho', 1651.6, 'kg/m3', 'submerged density')
    P.add('soil_phi', 32.0, 'deg', 'friction angle')
    P.add('soil_psi', 2.0, 'deg', 'dilation angle')
    P.add('soil_coh', 1.0e3, 'Pa', 'nominal cohesion')
    P.add('friction', 0.4, '-', 'steel-soil interface friction')

    P.add('umat_source', '', '-', 'VUMAT source (soil_model=umat)')
    P.add('umat_constants', '', '-', 'material constants file')
    P.add('umat_nsdv', 40, '-', 'number of state variables')
    P.add('sdv_init', '', '-', 'comma-separated initial SDV values')

    P.add('submit', False, '-', 'submit the job (True) or build for inspection only (False)')
    P.add('n_cpus', 4, '-', 'CPUs')
    P.add('n_domains', 0, '-', '0 -> same as n_cpus')
    return P.resolve()


def get_sector_angle(P):
    """Return the sector angle in radians."""
    if P.sector == 'quarter':
        return math.pi / 2.0
    return math.radians(float(P.wedge_angle))


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

def build_caisson_parts(model, P, theta):
    """Build the caisson skirt and lid parts as extruded prismatic solids.

    Modelled as a rigid body.
    """
    R, L, t, tl = P.r_caisson, P.l_skirt, P.t_wall, P.t_lid
    c, s = math.cos(theta), math.sin(theta)

    for name in ['caisson_skirt', 'caisson_lid']:
        if name in model.sketches:
            del model.sketches[name]
    if 'Caisson' in model.parts:
        del model.parts['Caisson']
    if 'CaissonLid' in model.parts:
        del model.parts['CaissonLid']

    # Skirt: sector annulus in X-Y plane (depth L in Z)
    sk_skirt = model.ConstrainedSketch(name='caisson_skirt', sheetSize=10.0 * R)
    sk_skirt.ArcByCenterEnds(center=(0.0, 0.0), point1=(R, 0.0), point2=(R * c, R * s),
                             direction=COUNTERCLOCKWISE)
    sk_skirt.ArcByCenterEnds(center=(0.0, 0.0), point1=(R - t, 0.0),
                             point2=((R - t) * c, (R - t) * s),
                             direction=COUNTERCLOCKWISE)
    sk_skirt.Line(point1=(R - t, 0.0), point2=(R, 0.0))
    sk_skirt.Line(point1=((R - t) * c, (R - t) * s), point2=(R * c, R * s))

    skirt = model.Part(name='Caisson', dimensionality=THREE_D,
                       type=DEFORMABLE_BODY)
    skirt.BaseSolidExtrude(sketch=sk_skirt, depth=L)

    lid = None
    if tl > 0.0:
        sk_lid = model.ConstrainedSketch(name='caisson_lid', sheetSize=10.0 * R)
        sk_lid.ArcByCenterEnds(center=(0.0, 0.0), point1=(R, 0.0), point2=(R * c, R * s),
                               direction=COUNTERCLOCKWISE)
        sk_lid.Line(point1=(0.0, 0.0), point2=(R, 0.0))
        sk_lid.Line(point1=(0.0, 0.0), point2=(R * c, R * s))

        lid = model.Part(name='CaissonLid', dimensionality=THREE_D,
                         type=DEFORMABLE_BODY)
        lid.BaseSolidExtrude(sketch=sk_lid, depth=tl)

    return skirt, lid


def build_soil_part(model, P, eulerian, theta):
    """The soil: a sector cylinder with 4 radial zones and depth partitions for structured hex meshing.

    Radial zones:
      1. Core plug:          r in [0, R_in]       (smooth coarsening inward to center)
      2. Inner skirt band:   r in [R_in, R]       (uniform fine zone: width = 5t)
      3. Outer skirt band:   r in [R, R_out]      (uniform fine zone: width = 5t)
      4. Far outer soil:     r in [R_out, Rs]     (smooth coarsening outward to boundary)

    Depth partitions:
      - Void layer:          z in [0, H]          (above mudline, CEL only)
      - Penetration layer:   z in [-D_pen, 0]     (uniform fine vertical elements)
      - Deep subsoil:        z in [-Ds, -D_pen]   (smooth vertical coarsening towards base)
    """
    R = P.r_caisson
    t = P.t_wall
    Rs = P.r_caisson * P.r_soil_mult
    Ds = P.l_skirt * P.d_soil_mult
    H = (P.void_mult * P.l_skirt) if eulerian else 0.0
    c, s = math.cos(theta), math.sin(theta)

    # Near-skirt fine zone boundaries (e.g. +- 5 skirt thicknesses)
    w_fine = 5.0 * t
    R_in = max(R * 0.5, R - w_fine)
    R_out = R + w_fine
    D_pen = min(Ds * 0.75, P.l_skirt * 1.5)

    for name in ['sk_core', 'sk_skirt_in', 'sk_skirt_out', 'sk_far']:
        if name in model.sketches:
            del model.sketches[name]
    for name in ['SoilCore', 'SoilSkirtIn', 'SoilSkirtOut', 'SoilFar', 'Soil']:
        if name in model.parts:
            del model.parts[name]
    asm = model.rootAssembly
    for name in list(asm.instances.keys()):
        del asm.instances[name]

    # 1. Zone 1: Core plug [0, R_in]
    sk1 = model.ConstrainedSketch(name='sk_core', sheetSize=10.0 * Rs)
    sk1.ArcByCenterEnds(center=(0.0, 0.0), point1=(R_in, 0.0), point2=(R_in * c, R_in * s),
                        direction=COUNTERCLOCKWISE)
    sk1.Line(point1=(0.0, 0.0), point2=(R_in, 0.0))
    sk1.Line(point1=(0.0, 0.0), point2=(R_in * c, R_in * s))
    p1 = model.Part(name='SoilCore', dimensionality=THREE_D,
                    type=(EULERIAN if eulerian else DEFORMABLE_BODY))
    p1.BaseSolidExtrude(sketch=sk1, depth=Ds + H)

    # 2. Zone 2: Inner skirt band [R_in, R] (width 5t)
    sk2 = model.ConstrainedSketch(name='sk_skirt_in', sheetSize=10.0 * Rs)
    sk2.ArcByCenterEnds(center=(0.0, 0.0), point1=(R, 0.0), point2=(R * c, R * s),
                        direction=COUNTERCLOCKWISE)
    sk2.ArcByCenterEnds(center=(0.0, 0.0), point1=(R_in, 0.0), point2=(R_in * c, R_in * s),
                        direction=COUNTERCLOCKWISE)
    sk2.Line(point1=(R_in, 0.0), point2=(R, 0.0))
    sk2.Line(point1=(R_in * c, R_in * s), point2=(R * c, R * s))
    p2 = model.Part(name='SoilSkirtIn', dimensionality=THREE_D,
                    type=(EULERIAN if eulerian else DEFORMABLE_BODY))
    p2.BaseSolidExtrude(sketch=sk2, depth=Ds + H)

    # 3. Zone 3: Outer skirt band [R, R_out] (width 5t)
    sk3 = model.ConstrainedSketch(name='sk_skirt_out', sheetSize=10.0 * Rs)
    sk3.ArcByCenterEnds(center=(0.0, 0.0), point1=(R_out, 0.0), point2=(R_out * c, R_out * s),
                        direction=COUNTERCLOCKWISE)
    sk3.ArcByCenterEnds(center=(0.0, 0.0), point1=(R, 0.0), point2=(R * c, R * s),
                        direction=COUNTERCLOCKWISE)
    sk3.Line(point1=(R, 0.0), point2=(R_out, 0.0))
    sk3.Line(point1=(R * c, R * s), point2=(R_out * c, R_out * s))
    p3 = model.Part(name='SoilSkirtOut', dimensionality=THREE_D,
                    type=(EULERIAN if eulerian else DEFORMABLE_BODY))
    p3.BaseSolidExtrude(sketch=sk3, depth=Ds + H)

    # 4. Zone 4: Far outer soil [R_out, Rs]
    sk4 = model.ConstrainedSketch(name='sk_far', sheetSize=10.0 * Rs)
    sk4.ArcByCenterEnds(center=(0.0, 0.0), point1=(Rs, 0.0), point2=(Rs * c, Rs * s),
                        direction=COUNTERCLOCKWISE)
    sk4.ArcByCenterEnds(center=(0.0, 0.0), point1=(R_out, 0.0), point2=(R_out * c, R_out * s),
                        direction=COUNTERCLOCKWISE)
    sk4.Line(point1=(R_out, 0.0), point2=(Rs, 0.0))
    sk4.Line(point1=(R_out * c, R_out * s), point2=(Rs * c, Rs * s))
    p4 = model.Part(name='SoilFar', dimensionality=THREE_D,
                    type=(EULERIAN if eulerian else DEFORMABLE_BODY))
    p4.BaseSolidExtrude(sketch=sk4, depth=Ds + H)

    # Merge all 4 concentric radial zones into a single structured multi-cell Soil part
    insts = (
        asm.Instance(name='_I1', part=p1, dependent=ON),
        asm.Instance(name='_I2', part=p2, dependent=ON),
        asm.Instance(name='_I3', part=p3, dependent=ON),
        asm.Instance(name='_I4', part=p4, dependent=ON),
    )
    asm.InstanceFromBooleanMerge(
        name='Soil', instances=insts,
        keepIntersections=ON, originalInstances=DELETE, domain=GEOMETRY)
    soil = model.parts['Soil']

    # Clean temporary instances and parts
    for inst_name in list(asm.instances.keys()):
        del asm.instances[inst_name]
    for pname in ['SoilCore', 'SoilSkirtIn', 'SoilSkirtOut', 'SoilFar']:
        if pname in model.parts:
            del model.parts[pname]

    # Partition depth layers:
    # 1. Soil surface (mudline) partition at depth Ds from bottom (if void exists)
    if eulerian and H > 0.0:
        dp_surf = soil.DatumPlaneByPrincipalPlane(principalPlane=XYPLANE, offset=Ds)
        soil.PartitionCellByDatumPlane(datumPlane=soil.datums[dp_surf.id], cells=soil.cells)

    # 2. Penetration depth partition at depth Ds - D_pen from bottom
    dp_pen = soil.DatumPlaneByPrincipalPlane(principalPlane=XYPLANE, offset=Ds - D_pen)
    soil.PartitionCellByDatumPlane(datumPlane=soil.datums[dp_pen.id], cells=soil.cells)

    return soil, Rs, Ds, H


# ---------------------------------------------------------------------------
# Meshing
# ---------------------------------------------------------------------------

def mesh_soil(soil, P, Rs, Ds, H, theta, eulerian):
    """Mesh the 4-zone partitioned soil part with structured, mapped HEX elements."""
    R = P.r_caisson
    t = P.t_wall
    w_fine = 5.0 * t
    R_in = max(R * 0.5, R - w_fine)
    R_out = R + w_fine
    D_pen = min(Ds * 0.75, P.l_skirt * 1.5)

    if eulerian:
        cel.set_eulerian_element_type(soil)
    else:
        soil.setElementType(
            regions=(soil.cells,),
            elemTypes=(mesh.ElemType(elemCode=C3D8R, elemLibrary=EXPLICIT),))

    soil.setMeshControls(regions=soil.cells, elemShape=HEX, technique=SWEEP)

    # Baseline seed
    soil.seedPart(size=P.seed_coarse, deviationFactor=0.1, minSizeFactor=0.1)

    # 1. Circumferential arc edges:
    if P.sector == 'wedge':
        n_circ = P.n_circ_elem
    else:
        n_circ = max(4, int(round(R * theta / P.seed_fine)))

    for e in soil.edges:
        v_idxs = e.getVertices()
        if len(v_idxs) >= 2:
            p1 = soil.vertices[v_idxs[0]].pointOn[0]
            p2 = soil.vertices[v_idxs[1]].pointOn[0]
            if abs(p1[2] - p2[2]) < 1e-4:
                r1 = math.sqrt(p1[0] ** 2 + p1[1] ** 2)
                r2 = math.sqrt(p2[0] ** 2 + p2[1] ** 2)
                # Arc has same radius at both ends and non-zero radius
                if abs(r1 - r2) < 1e-4 and r1 > 1e-4:
                    soil.seedEdgeByNumber(edges=soil.edges[e.index:e.index + 1],
                                          number=n_circ, constraint=FINER)

    # 2. Vertical edges (depth layers in part coords Z in [0, Ds + H]):
    # - Top void layer: Z in [Ds, Ds + H] -> uniform seed_fine
    # - Penetration layer: Z in [Ds - D_pen, Ds] -> uniform seed_fine
    # - Deep subsoil layer: Z in [0, Ds - D_pen] -> smooth bias down to seed_coarse
    for e in soil.edges:
        v_idxs = e.getVertices()
        if len(v_idxs) >= 2:
            p1 = soil.vertices[v_idxs[0]].pointOn[0]
            p2 = soil.vertices[v_idxs[1]].pointOn[0]
            if abs(p1[0] - p2[0]) < 1e-4 and abs(p1[1] - p2[1]) < 1e-4 and abs(p1[2] - p2[2]) > 1e-4:
                z_top = max(p1[2], p2[2])
                # Top void layer (Z in [Ds, Ds + H])
                if z_top > Ds + 1e-4:
                    soil.seedEdgeBySize(edges=soil.edges[e.index:e.index + 1],
                                        size=P.seed_fine, constraint=FINER)
                # Penetration layer (Z in [Ds - D_pen, Ds])
                elif z_top > Ds - D_pen + 1e-4:
                    soil.seedEdgeBySize(edges=soil.edges[e.index:e.index + 1],
                                        size=P.seed_fine, constraint=FINER)
                # Deep subsoil layer (Z in [0, Ds - D_pen])
                else:
                    if p1[2] > p2[2]:
                        soil.seedEdgeByBias(biasMethod=SINGLE,
                                            end1Edges=soil.edges[e.index:e.index + 1],
                                            minSize=P.seed_fine, maxSize=P.seed_coarse,
                                            constraint=FINER)
                    else:
                        soil.seedEdgeByBias(biasMethod=SINGLE,
                                            end2Edges=soil.edges[e.index:e.index + 1],
                                            minSize=P.seed_fine, maxSize=P.seed_coarse,
                                            constraint=FINER)

    # 3. Radial edges:
    # - Zone 1 Core [0, R_in]: bias from R_in (seed_fine) to center 0 (seed_fine * 2.5)
    # - Zone 2 Skirt In [R_in, R] (5t band): uniform seed_fine
    # - Zone 3 Skirt Out [R, R_out] (5t band): uniform seed_fine
    # - Zone 4 Far Soil [R_out, Rs]: bias from R_out (seed_fine) to Rs (seed_coarse)
    for e in soil.edges:
        v_idxs = e.getVertices()
        if len(v_idxs) >= 2:
            p1 = soil.vertices[v_idxs[0]].pointOn[0]
            p2 = soil.vertices[v_idxs[1]].pointOn[0]
            if abs(p1[2] - p2[2]) < 1e-4:
                r1 = math.sqrt(p1[0] ** 2 + p1[1] ** 2)
                r2 = math.sqrt(p2[0] ** 2 + p2[1] ** 2)
                if abs(r1 - r2) > 1e-4:
                    rmax = max(r1, r2)
                    if rmax <= R_in + 1e-4:
                        if r1 > r2:
                            soil.seedEdgeByBias(biasMethod=SINGLE,
                                                end1Edges=soil.edges[e.index:e.index + 1],
                                                minSize=P.seed_fine,
                                                maxSize=P.seed_fine * 2.5,
                                                constraint=FINER)
                        else:
                            soil.seedEdgeByBias(biasMethod=SINGLE,
                                                end2Edges=soil.edges[e.index:e.index + 1],
                                                minSize=P.seed_fine,
                                                maxSize=P.seed_fine * 2.5,
                                                constraint=FINER)
                    elif rmax <= R + 1e-4 or rmax <= R_out + 1e-4:
                        soil.seedEdgeBySize(edges=soil.edges[e.index:e.index + 1],
                                            size=P.seed_fine, constraint=FINER)
                    else:
                        if r1 < r2:
                            soil.seedEdgeByBias(biasMethod=SINGLE,
                                                end1Edges=soil.edges[e.index:e.index + 1],
                                                minSize=P.seed_fine,
                                                maxSize=P.seed_coarse,
                                                constraint=FINER)
                        else:
                            soil.seedEdgeByBias(biasMethod=SINGLE,
                                                end2Edges=soil.edges[e.index:e.index + 1],
                                                minSize=P.seed_fine,
                                                maxSize=P.seed_coarse,
                                                constraint=FINER)

    soil.generateMesh()


def mesh_caisson(caisson, lid, P, theta):
    """Mesh caisson skirt and lid parts with fine vertical and matching horizontal seeds."""
    R, L, t, tl = P.r_caisson, P.l_skirt, P.t_wall, P.t_lid

    caisson.setElementType(
        regions=(caisson.cells,),
        elemTypes=(mesh.ElemType(elemCode=C3D8R, elemLibrary=EXPLICIT),))
    caisson.setMeshControls(regions=caisson.cells, elemShape=HEX,
                            technique=SWEEP)

    vert_edges = []
    thick_edges = []
    arc_edges = []

    for e in caisson.edges:
        try:
            v_idxs = e.getVertices()
            if len(v_idxs) >= 2:
                p1 = caisson.vertices[v_idxs[0]].pointOn[0]
                p2 = caisson.vertices[v_idxs[1]].pointOn[0]
                # Vertical edge along skirt length L
                if abs(p1[0] - p2[0]) < 1e-4 and abs(p1[1] - p2[1]) < 1e-4 and abs(p1[2] - p2[2]) > 0.01 * L:
                    vert_edges.append(e)
                # Radial edge across skirt thickness t
                elif abs(p1[2] - p2[2]) < 1e-4 and abs(math.sqrt(p1[0] ** 2 + p1[1] ** 2) - math.sqrt(p2[0] ** 2 + p2[1] ** 2)) > 0.5 * t:
                    thick_edges.append(e)
                # Arc edge across wedge/quarter
                elif abs(p1[2] - p2[2]) < 1e-4:
                    arc_edges.append(e)
        except Exception:
            pass

    # 1. Seed vertical edges along skirt length with seed_fine
    if vert_edges:
        arr = caisson.edges[vert_edges[0].index:vert_edges[0].index + 1]
        for e in vert_edges[1:]:
            arr = arr + caisson.edges[e.index:e.index + 1]
        caisson.seedEdgeBySize(edges=arr, size=P.seed_fine, constraint=FINER)

    # 2. Seed across wall thickness (1 element)
    if thick_edges:
        arr = caisson.edges[thick_edges[0].index:thick_edges[0].index + 1]
        for e in thick_edges[1:]:
            arr = arr + caisson.edges[e.index:e.index + 1]
        caisson.seedEdgeByNumber(edges=arr, number=1, constraint=FINER)

    # 3. Seed circumferential arc edges (for wedge: n_circ_elem)
    if arc_edges:
        arr = caisson.edges[arc_edges[0].index:arc_edges[0].index + 1]
        for e in arc_edges[1:]:
            arr = arr + caisson.edges[e.index:e.index + 1]
        n_elem = P.n_circ_elem if P.sector == 'wedge' else max(1, int(round(R * theta / P.seed_fine)))
        caisson.seedEdgeByNumber(edges=arr, number=n_elem, constraint=FINER)

    caisson.generateMesh()

    if lid is not None:
        lid.setElementType(
            regions=(lid.cells,),
            elemTypes=(mesh.ElemType(elemCode=C3D8R, elemLibrary=EXPLICIT),))
        lid.setMeshControls(regions=lid.cells, elemShape=HEX, technique=SWEEP)

        lid_vert = []
        lid_rad = []
        lid_arc = []

        for e in lid.edges:
            try:
                v_idxs = e.getVertices()
                if len(v_idxs) >= 2:
                    p1 = lid.vertices[v_idxs[0]].pointOn[0]
                    p2 = lid.vertices[v_idxs[1]].pointOn[0]
                    if abs(p1[0] - p2[0]) < 1e-4 and abs(p1[1] - p2[1]) < 1e-4 and abs(p1[2] - p2[2]) > 0.5 * tl:
                        lid_vert.append(e)
                    elif abs(p1[2] - p2[2]) < 1e-4 and abs(math.sqrt(p1[0] ** 2 + p1[1] ** 2) - math.sqrt(p2[0] ** 2 + p2[1] ** 2)) > 0.01 * R:
                        lid_rad.append(e)
                    elif abs(p1[2] - p2[2]) < 1e-4:
                        lid_arc.append(e)
            except Exception:
                pass

        if lid_vert:
            arr = lid.edges[lid_vert[0].index:lid_vert[0].index + 1]
            for e in lid_vert[1:]:
                arr = arr + lid.edges[e.index:e.index + 1]
            lid.seedEdgeByNumber(edges=arr, number=1, constraint=FINER)

        if lid_arc:
            arr = lid.edges[lid_arc[0].index:lid_arc[0].index + 1]
            for e in lid_arc[1:]:
                arr = arr + lid.edges[e.index:e.index + 1]
            n_elem = P.n_circ_elem if P.sector == 'wedge' else max(1, int(round(R * theta / P.seed_fine)))
            lid.seedEdgeByNumber(edges=arr, number=n_elem, constraint=FINER)

        if lid_rad:
            lid_rad_end1, lid_rad_end2 = [], []
            for e in lid_rad:
                v_idxs = e.getVertices()
                p1 = lid.vertices[v_idxs[0]].pointOn[0]
                p2 = lid.vertices[v_idxs[1]].pointOn[0]
                r1 = math.sqrt(p1[0] ** 2 + p1[1] ** 2)
                r2 = math.sqrt(p2[0] ** 2 + p2[1] ** 2)
                if r1 > r2:
                    lid_rad_end1.append(e)
                else:
                    lid_rad_end2.append(e)
            if lid_rad_end1:
                arr = lid.edges[lid_rad_end1[0].index:lid_rad_end1[0].index + 1]
                for e in lid_rad_end1[1:]:
                    arr = arr + lid.edges[e.index:e.index + 1]
                lid.seedEdgeByBias(biasMethod=SINGLE, end1Edges=arr,
                                   minSize=P.seed_fine, maxSize=P.seed_fine * 3.0, constraint=FINER)
            if lid_rad_end2:
                arr = lid.edges[lid_rad_end2[0].index:lid_rad_end2[0].index + 1]
                for e in lid_rad_end2[1:]:
                    arr = arr + lid.edges[e.index:e.index + 1]
                lid.seedEdgeByBias(biasMethod=SINGLE, end2Edges=arr,
                                   minSize=P.seed_fine, maxSize=P.seed_fine * 3.0, constraint=FINER)

        lid.generateMesh()


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def build(P, model_name, case):
    theta = get_sector_angle(P)
    eulerian = (P.method == 'cel')

    # Remove all current and old models in mdb so no stale models linger
    _tmp = '_init_clean_model_'
    if _tmp not in mdb.models:
        mdb.Model(name=_tmp)
    if model_name in mdb.models:
        del mdb.models[model_name]
    model = mdb.Model(name=model_name)

    # Delete all other models from mdb so ONLY model_name remains
    for m in list(mdb.models.keys()):
        if m != model_name:
            try:
                del mdb.models[m]
            except Exception:
                pass

    caisson, lid = build_caisson_parts(model, P, theta)
    soil, Rs, Ds, H = build_soil_part(model, P, eulerian, theta)

    # -- materials ---------------------------------------------------------
    _soil_material(model, P)
    materials.steel(model, name='SteelMat')

    if eulerian:
        _section, evf_key = cel.eulerian_section(model, 'SoilSec', 'SoilMat')
        soil.SectionAssignment(region=regionToolset.Region(cells=soil.cells),
                               sectionName='SoilSec')
    else:
        evf_key = None
        model.HomogeneousSolidSection(name='SoilSec', material='SoilMat',
                                      thickness=None)
        soil.SectionAssignment(region=regionToolset.Region(cells=soil.cells),
                               sectionName='SoilSec',
                               offsetType=MIDDLE_SURFACE,
                               thicknessAssignment=FROM_SECTION)

    model.HomogeneousSolidSection(name='CaissonSec', material='SteelMat',
                                  thickness=None)
    caisson.SectionAssignment(
        region=regionToolset.Region(cells=caisson.cells),
        sectionName='CaissonSec', offsetType=MIDDLE_SURFACE,
        thicknessAssignment=FROM_SECTION)
    if lid is not None:
        lid.SectionAssignment(
            region=regionToolset.Region(cells=lid.cells),
            sectionName='CaissonSec', offsetType=MIDDLE_SURFACE,
            thicknessAssignment=FROM_SECTION)

    # -- mesh --------------------------------------------------------------
    mesh_soil(soil, P, Rs, Ds, H, theta, eulerian)
    mesh_caisson(caisson, lid, P, theta)

    n_soil = len(soil.elements)
    if n_soil == 0:
        raise RuntimeError('the soil mesh is empty')

    # -- assembly ----------------------------------------------------------
    asm = model.rootAssembly
    asm.DatumCsysByDefault(CARTESIAN)
    soil_inst = asm.Instance(name='SoilInst', part=soil, dependent=ON)
    cai_inst = asm.Instance(name='CaissonInst', part=caisson, dependent=ON)
    asm.translate(instanceList=('SoilInst',), vector=(0.0, 0.0, -Ds))
    asm.translate(instanceList=('CaissonInst',), vector=(0.0, 0.0, 1.0e-6))

    body_cells = cai_inst.cells
    if lid is not None:
        lid_inst = asm.Instance(name='CaissonLidInst', part=lid, dependent=ON)
        asm.translate(instanceList=('CaissonLidInst',), vector=(0.0, 0.0, P.l_skirt + 1.0e-6))
        body_cells = body_cells + lid_inst.cells

    if not eulerian:
        asm.Set(name='SoilAll', elements=soil_inst.elements)

    # -- rigid caisson -----------------------------------------------------
    rp = asm.ReferencePoint(point=(0.0, 0.0, P.l_skirt + P.t_lid / 2.0 + 1.0e-6))
    rp_region = regionToolset.Region(
        referencePoints=(asm.referencePoints[rp.id],))
    asm.Set(name='CaissonRP', referencePoints=(asm.referencePoints[rp.id],))
    model.RigidBody(name='CaissonRigid', refPointRegion=rp_region,
                    bodyRegion=regionToolset.Region(cells=body_cells),
                    refPointAtCOM=ON)

    # -- Eulerian initial volume fraction ----------------------------------
    if eulerian:
        filled = soil_inst.cells.getByBoundingBox(zMin=-Ds - 1e-6,
                                                  zMax=0.0 + 1e-6)
        if len(filled) == 0:
            raise RuntimeError('no Eulerian cells below z = 0')
        cel.assign_material(model, asm, soil_inst,
                            asm.Set(name='SoilFilled', cells=filled))
        cel.check_void_fraction(asm, soil_inst, 'SoilFilled')

    # -- steps -------------------------------------------------------------
    jack_depth = P.final_depth if case == 'J' else P.jack_depth
    t_jack = jack_depth / float(P.ind_vel)
    steps.explicit_step(model, 'Jack', 'Initial', t_jack, nlgeom=True)
    steps.smooth_ramp(model, 'Ramp', P.ramp_frac, t_jack)
    steps.energy_output(model, 'Jack', interval=200)

    t_suction = 0.0
    if case != 'J':
        t_suction = (P.final_depth - P.jack_depth) / float(P.ind_vel)
        steps.explicit_step(model, 'Suction', 'Jack', t_suction, nlgeom=True)
        steps.smooth_ramp(model, 'SuctionRamp', P.ramp_frac, t_suction)

    for step_name in (['Jack'] + (['Suction'] if case != 'J' else [])):
        h_name = 'RP_' + step_name
        if h_name in model.historyOutputRequests:
            model.historyOutputRequests[h_name].setValues(
                variables=('U1', 'U2', 'U3', 'RF1', 'RF2', 'RF3'),
                numIntervals=500)
        else:
            model.HistoryOutputRequest(
                name=h_name, createStepName=step_name,
                region=asm.sets['CaissonRP'],
                variables=('U1', 'U2', 'U3', 'RF1', 'RF2', 'RF3'),
                numIntervals=500)

    f_vars = ('S', 'PE', 'PEEQ', 'LE', 'U', 'V', 'A', 'RF', 'CSTRESS',
              'EVF', 'SDV', 'STATUS')
    if len(model.fieldOutputRequests) > 0:
        for fo in list(model.fieldOutputRequests.values()):
            try:
                fo.setValues(variables=f_vars, numIntervals=25)
            except Exception:
                pass
    else:
        try:
            model.FieldOutputRequest(
                name='F-Output-1', createStepName='Jack',
                variables=f_vars, numIntervals=25)
        except Exception:
            pass

    # -- boundary conditions ----------------------------------------------
    _soil_bcs(model, asm, soil_inst, Rs, Ds, H, theta, P)

    # Caisson guide: translation only along Z
    model.DisplacementBC(name='CaissonGuide', createStepName='Initial',
                         region=asm.sets['CaissonRP'],
                         u1=0.0, u2=0.0, ur1=0.0, ur2=0.0, ur3=0.0,
                         distributionType=UNIFORM)

    model.VelocityBC(name='Jacking', createStepName='Jack',
                     region=asm.sets['CaissonRP'], v3=-P.ind_vel,
                     amplitude='Ramp', distributionType=UNIFORM)

    suction = 0.0
    if case != 'J':
        suction = P.delta_p * (2.0 if case == 'S2' else 1.0)
        _apply_suction(model, asm, cai_inst, P, suction, theta)

    # -- contact -----------------------------------------------------------
    contact.friction_property(model, 'Interface', mu=P.friction, hard=True)
    contact.general_contact(model, 'Jack', 'Interface')

    # -- ALE ---------------------------------------------------------------
    ale_elements = 0
    if not eulerian:
        ale_elements = _add_ale(model, asm, soil_inst, P, n_soil,
                                ['Jack'] + (['Suction'] if case != 'J' else []))

    # -- display in CAE GUI viewport if available ---------------------------
    display_in_viewport(asm)

    return {'model': model, 'assembly': asm, 'soil_inst': soil_inst,
            'n_soil': n_soil, 'ale_elements': ale_elements,
            'suction': suction, 'eulerian': eulerian,
            't_jack': t_jack, 't_suction': t_suction, 'jack_depth': jack_depth,
            'theta': theta}


def display_in_viewport(model_or_assembly):
    """If running interactively inside Abaqus/CAE GUI, display the assembly in the viewport."""
    try:
        from abaqus import session
        from abaqusConstants import ON
        if hasattr(session, 'viewports'):
            vp_name = getattr(session, 'currentViewportName', 'Viewport: 1')
            if vp_name in session.viewports:
                vp = session.viewports[vp_name]
                asm = getattr(model_or_assembly, 'rootAssembly', model_or_assembly)
                vp.setValues(displayedObject=asm)
                if hasattr(vp, 'assemblyDisplay'):
                    vp.assemblyDisplay.setValues(mesh=ON)
    except Exception:
        pass


def build_model(case='S', sector='wedge', method='cel', P=None, model_name=None):
    """Generate the suction caisson model directly in the Abaqus session.

    Usage inside Abaqus/CAE GUI CLI or script:
        >>> import suction_caisson
        >>> model = suction_caisson.build_model('S', sector='wedge', method='cel')
    """
    if P is None:
        P = make_params()
    if sector:
        P.sector = sector
    if method:
        P.method = method
    if model_name is None:
        model_name = STUDY
    h = build(P, model_name, case)
    display_in_viewport(h['assembly'])
    return h['model']


def _apply_suction(model, asm, cai_inst, P, delta_p, theta):
    """Phase 2 loading: the net downward force from underpressure on the sector area.

    Area for sector angle theta:
        A = 0.5 * theta * R^2
        F = delta_p * A

    The caisson is released from velocity control in this step and allowed to
    penetrate under the applied force.
    """
    R = P.r_caisson
    sector_area = 0.5 * theta * (R ** 2)
    force = delta_p * sector_area

    # Release prescribed velocity so caisson responds to force
    model.boundaryConditions['Jacking'].deactivate('Suction')
    model.ConcentratedForce(name='SuctionForce', createStepName='Suction',
                            region=asm.sets['CaissonRP'], cf3=-force,
                            amplitude='SuctionRamp', distributionType=UNIFORM)
    print('  suction %.1f kPa -> %.2f N on %s model (angle %.2f deg, area %.5f m2)'
          % (delta_p / 1e3, force, P.sector, math.degrees(theta), sector_area))
    return force


def _add_ale(model, asm, soil_inst, P, n_soil, step_names):
    """Two adaptive regions: one around the skirt tip, one inside the plug.

    Two regions rather than one because the two zones deform for different
    reasons -- the tip shears a narrow band, the plug heaves as a body -- and
    because two well-separated regions parallelise far better than one large
    one.

    They must not touch: regions sharing a face are treated as one region.
    """
    from abaqusConstants import UNIFORM as UNIFORM_SMOOTH
    ale.make_controls(model, 'ALE_BC', smoothing=UNIFORM_SMOOTH)

    R, L, t = P.r_caisson, P.l_skirt, P.t_wall
    depth = P.final_depth
    gap = 2.0 * P.seed_fine
    z_min = -(depth + 6.0 * P.seed_fine)

    # Region 1 is a true cylindrical annulus around the skirt. The previous
    # rectangular selector contained the entire plug selector, so the overlap
    # guard below correctly rejected every default ALE build.
    tip_r_min = R - t - gap
    tip_r_max = R + 4.0 * t
    plug_r_max = tip_r_min - gap
    if plug_r_max <= 0.0:
        raise ValueError('ALE gap is too large for the caisson radius')

    n_tip, bbox_tip = ale.cylindrical_element_set(
        asm, soil_inst, 'ALE_Tip', tip_r_min, tip_r_max, z_min, 0.0)
    ale.describe_box_set('ALE_Tip', n_tip, bbox_tip, total=n_soil)
    n_plug, bbox_plug = ale.cylindrical_element_set(
        asm, soil_inst, 'ALE_Plug', 0.0, plug_r_max, z_min, 0.0)
    ale.describe_box_set('ALE_Plug', n_plug, bbox_plug, total=n_soil)

    # Overlapping domains are a real error: an element in two domains is
    # smoothed twice per adaptive increment with no warning. Keep the explicit
    # check as a regression guard even though the radial selectors are disjoint.
    tip_labels = set(e.label for e in asm.sets['ALE_Tip'].elements)
    plug_labels = set(e.label for e in asm.sets['ALE_Plug'].elements)
    overlap = tip_labels & plug_labels
    if overlap:
        raise RuntimeError(
            '%d element(s) are in BOTH adaptive regions. Overlapping adaptive '
            'mesh domains are smoothed twice per increment and Abaqus does not '
            'warn about it. Increase the gap between the boxes, or build the '
            'tip region as an annulus.' % len(overlap))

    for step_name in step_names[:1]:
        ale.add_domain(model, step_name, asm.sets['ALE_Tip'], 'ALE_BC',
                       initial_mesh_sweeps=5)
    return n_tip + n_plug


def _soil_material(model, P):
    kw = dict(name='SoilMat', youngs=P.soil_e, poisson=P.soil_nu,
              density=P.soil_rho)
    if P.soil_model == 'elastic':
        return materials.elastic_soil(model, **kw)
    if P.soil_model == 'mc':
        return materials.mohr_coulomb_soil(model, friction=P.soil_phi,
                                           dilation=P.soil_psi,
                                           cohesion=P.soil_coh, **kw)
    if P.soil_model == 'dp':
        beta, psi = materials.dp_from_mc(P.soil_phi, P.soil_psi)
        return materials.drucker_prager_soil(model, friction=beta,
                                             dilation=psi, **kw)
    if P.soil_model == 'umat':
        if not P.umat_constants:
            raise ValueError('soil_model=umat needs FLD_UMAT_CONSTANTS')
        constants = materials.read_constants(P.umat_constants)
        return materials.user_material(model, 'SoilMat', constants,
                                       P.umat_nsdv, P.soil_rho)
    raise ValueError(P.soil_model)


def _soil_bcs(model, asm, inst, Rs, Ds, H, theta, P):
    """Symmetry on radial cut faces, roller on outer curved face, encastre base."""
    c, s = math.cos(theta), math.sin(theta)

    # 1. Base face at z = -Ds
    base = inst.faces.getByBoundingBox(zMin=-Ds - 1e-6, zMax=-Ds + 1e-6)
    if len(base) == 0:
        raise RuntimeError('soil base face not found at z = %g' % -Ds)

    # 2. Outer curved face (r = Rs)
    curved = inst.faces.getByBoundingCylinder(
        center1=(0.0, 0.0, -Ds - 1e-3), center2=(0.0, 0.0, H + 1e-3),
        radius=Rs * 1.001)
    outer = [f for f in curved
             if abs(math.sqrt(f.pointOn[0][0] ** 2 + f.pointOn[0][1] ** 2) - Rs) < 1e-4]
    if not outer:
        raise RuntimeError('the outer curved face was not found at Rs = %g' % Rs)

    arr_outer = inst.faces[outer[0].index:outer[0].index + 1]
    for f in outer[1:]:
        arr_outer = arr_outer + inst.faces[f.index:f.index + 1]
    outer_region = regionToolset.Region(faces=arr_outer)

    # 3. Symmetry boundary conditions
    if P.sector == 'quarter':
        model.EncastreBC(name='Base', createStepName='Initial',
                         region=regionToolset.Region(faces=base))
        sym_x = inst.faces.getByBoundingBox(xMin=-1e-6, xMax=1e-6)
        sym_y = inst.faces.getByBoundingBox(yMin=-1e-6, yMax=1e-6)
        model.XsymmBC(name='SymX', createStepName='Initial',
                      region=regionToolset.Region(faces=sym_x))
        model.YsymmBC(name='SymY', createStepName='Initial',
                      region=regionToolset.Region(faces=sym_y))
        model.DisplacementBC(name='OuterRoller', createStepName='Initial',
                             region=outer_region, u1=0.0, u2=0.0,
                             distributionType=UNIFORM)
    else:
        # Cylindrical datum CSYS for wedge symmetry and base/outer BCs
        cyl_csys = asm.DatumCsysByThreePoints(
            name='CylindricalCSYS',
            coordSysType=CYLINDRICAL,
            origin=(0.0, 0.0, 0.0),
            point1=(Rs, 0.0, 0.0),
            point2=(Rs * c, Rs * s, 0.0))
        datum_csys = asm.datums[cyl_csys.id]

        # Fix base in cylindrical CSYS (u1=u2=u3=0) so coordinate systems match
        model.DisplacementBC(
            name='Base', createStepName='Initial',
            region=regionToolset.Region(faces=base),
            u1=0.0, u2=0.0, u3=0.0,
            localCsys=datum_csys, distributionType=UNIFORM)

        # Radial face at theta = 0 (y = 0 plane)
        f_theta0 = [f for f in inst.faces
                    if abs(f.pointOn[0][1]) < 1e-4 and f.pointOn[0][0] > -1e-6]

        # Radial face at theta = theta_wedge (-x*sin(theta) + y*cos(theta) = 0)
        f_theta_wedge = [f for f in inst.faces
                         if abs(-f.pointOn[0][0] * s + f.pointOn[0][1] * c) < 1e-4
                         and (f.pointOn[0][0] ** 2 + f.pointOn[0][1] ** 2) > 1e-6]

        sym_faces = f_theta0 + f_theta_wedge
        if len(sym_faces) == 0:
            raise RuntimeError('no symmetry faces found for wedge sector')

        arr_sym = inst.faces[sym_faces[0].index:sym_faces[0].index + 1]
        for f in sym_faces[1:]:
            arr_sym = arr_sym + inst.faces[f.index:f.index + 1]

        model.DisplacementBC(
            name='WedgeSymmetry', createStepName='Initial',
            region=regionToolset.Region(faces=arr_sym),
            u2=0.0, localCsys=datum_csys, distributionType=UNIFORM)

        model.DisplacementBC(
            name='OuterRoller', createStepName='Initial',
            region=outer_region, u1=0.0, localCsys=datum_csys,
            distributionType=UNIFORM)


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------

def run_case(case, workdir, P, single_model=True):
    theta_deg = 90.0 if P.sector == 'quarter' else float(P.wedge_angle)
    print('  %s: %s  [method=%s, sector=%s (%.1f deg)]' %
          (case, CASE_DOC[case], P.method, P.sector, theta_deg))

    if P.soil_model == 'umat' and not P.umat_source:
        raise ValueError('soil_model=umat needs FLD_UMAT_SOURCE')

    model_name = STUDY if single_model else ('Sc_' + case)
    job_name = 'sc_%s_%s' % (P.method, case)

    h = build(P, model_name, case)
    print('  soil elements: %d   adaptive: %d' % (h['n_soil'],
                                                  h['ale_elements']))

    steps.report_time_budget(P.seed_fine, P.soil_e, P.soil_nu, P.soil_rho,
                             P.final_depth, P.ind_vel)

    staged = ''
    if P.soil_model == 'umat' and P.umat_source:
        subroutines.describe(P.umat_source)
        staged = subroutines.stage(P.umat_source, workdir)

    n_cpus = int(os.environ.get('FLD_NCPU', P.n_cpus))
    n_dom = int(os.environ.get('FLD_NDOMAINS', P.n_domains or n_cpus))
    job = jobs.make_explicit_job(model_name, job_name, n_cpus=n_cpus,
                                 n_domains=n_dom, user_subroutine=staged,
                                 description=CASE_DOC[case])
    inp = jobs.write_input(job, workdir)

    if P.method == 'ale':
        inpedit.inject_diagnostics(inp, mode='summary')
        # The plug region needs its own *Adaptive Mesh line: CAE wrote only one.
        inpedit.inject_extra_ale_domains(inp, ['ALE_Plug'], controls='ALE_BC',
                                         initial_mesh_sweeps=5)
    if P.soil_model == 'umat':
        if P.sdv_init.strip():
            values = [float(v) for v in P.sdv_init.replace(' ', '').split(',')]
            initial_set = 'SoilFilled' if P.method == 'cel' else 'SoilAll'
            materials.write_sdv_initial_conditions(inp, initial_set, values,
                                                   P.umat_nsdv)
        else:
            materials.sdv_initial_conditions_user(inp)

    chk = report.InpCheck(inp)
    chk.requires(r'^\*Dynamic, Explicit', 'explicit dynamics')
    chk.requires(r'^\*Contact\b', 'general contact')
    chk.requires(r'^\*Rigid Body', 'rigid caisson body')
    if P.method == 'ale':
        chk.requires(r'^\*Adaptive Mesh,.*elset=ALE_Tip', 'tip region')
        chk.requires(r'^\*Adaptive Mesh,.*elset=ALE_Plug', 'plug region')
        chk.requires(r'^\*Diagnostics, adaptive mesh=summary', 'ALE diagnostics')
    else:
        chk.requires(r'^\*Eulerian Section', 'Eulerian soil')
        chk.requires(r'^\*Initial Conditions, type=VOLUME FRACTION',
                     'initial volume fraction')
    if case != 'J':
        chk.requires(r'^\*Step, name=Suction', 'the suction step exists')
        chk.requires(r'^\*Cload', 'the suction force is applied')
    chk.report()

    if not P.submit:
        return {'method': P.method, 'sector': P.sector, 'suction_kPa': h['suction'] / 1e3,
                'elements': h['n_soil'], 'submitted': False}

    jobs.submit(job)
    st = jobs.status(job_name, workdir)

    row = {'method': P.method,
           'sector': P.sector,
           'suction_kPa': h['suction'] / 1e3,
           'elements': h['n_soil'],
           'adaptive_el': h['ale_elements'],
           'increments': st['increments'],
           'completed': st['completed'],
           'abort': (st['abort_reason'] or '')[:45]}

    if P.method == 'ale':
        msg = os.path.join(workdir, job_name + '.msg')
        if os.path.isfile(msg):
            info = ale.read_msg_activity(msg)
            row['pct_moved'] = info['avg_pct_moved']
            if not info['active']:
                print('  *** ALE was DEFINED BUT INERT ***')

    odb = os.path.join(workdir, job_name + '.odb')
    if os.path.isfile(odb):
        r = energy.ratios(energy.read_energies(odb))
        row['ke_peak_%'] = 100.0 * r['ALLKE/ALLIE']['peak']
        row['grade'] = energy.verdict(r)
    return row


def main():
    workdir = config.workdir(STUDY)
    os.chdir(workdir)

    tee = report.start_log(os.path.join(workdir, STUDY + '.log'),
                           'SUCTION CAISSON INSTALLATION')
    try:
        print(__doc__)
        P = make_params()
        P.show()
        P.write_json(os.path.join(workdir, STUDY + '_params.json'))

        report.banner('MODELLING LIMITATION -- READ THIS', level=1)
        print("""
  This model applies suction as a net downward force on the caisson lid. It does
  NOT model the seepage gradient through the soil plug.

  In reality the upward flow inside the caisson loosens the plug, reduces the
  effective stress at the skirt tip and cuts inner friction. That is the
  mechanism that makes suction installation work in dense sand. Without it this
  model over-predicts the required suction, and it cannot reproduce plug heave
  or piping failure at all.

  Modelling it properly needs a coupled pore-fluid formulation. The Staubach
  upstream repository has a hydro-mechanically coupled VUMAT; it is not
  vendored here.
""")

        cases_env = os.environ.get('FLD_CASES')
        if cases_env:
            cases = [c.strip() for c in cases_env.split(',') if c.strip()]
        else:
            cases = [P.case]

        is_single = (len(cases) == 1)
        rows = runner.run_study(
            STUDY, cases, lambda c, w: run_case(c, w, P, single_model=is_single),
            workdir, submit=P.submit)
        runner.write_summary_csv(
            os.path.join(workdir, STUDY + '_summary.csv'), rows)

        # Clean up empty default Model-1 if new models were created
        if 'Model-1' in mdb.models and len(mdb.models['Model-1'].parts) == 0 and len(mdb.models) > 1:
            try:
                del mdb.models['Model-1']
            except Exception:
                pass

        # Switch GUI viewport to the generated model
        active_model_name = STUDY if is_single else ('Sc_' + cases[0])
        if active_model_name in mdb.models:
            display_in_viewport(mdb.models[active_model_name])
        elif len(mdb.models) > 0:
            display_in_viewport(mdb.models[list(mdb.models.keys())[0]])

        cae_path = os.path.join(workdir, STUDY + '.cae')
        try:
            mdb.saveAs(pathName=cae_path)
            print('  saved CAE model database: %s' % cae_path)
        except Exception as exc:
            print('  *** could not save CAE database (%s) ***' % exc)

        if not P.submit:
            report.banner('MODEL INSPECTION', level=1)
            print("""
  Single model ('%s') generated and input deck written without submitting solver job.

  Configuration:
    Sector: %s (%s, %.1f deg)
    Method: %s (%s)
    Case:   %s (%s)

  To switch settings:
    * In script (make_params):
        P.add('sector', 'wedge', ...)    # 'wedge' (1-elem width) or 'quarter' (90-deg)
        P.add('method', 'cel', ...)      # 'cel' (Eulerian) or 'ale'
        P.add('case', 'S', ...)          # 'S' (jacked+suction), 'J' (jacked), 'S2'
    * Via environment variables:
        set FLD_SECTOR=quarter (or wedge)
        set FLD_WEDGE_ANGLE=5.0
        set FLD_METHOD=ale     (or cel)
        set FLD_CASE=J         (or S, S2)
        set FLD_SUBMIT=1       (to submit solver analysis)

  To inspect the model:
    * Open in Abaqus/CAE GUI:
        abaqus cae database=%s
    * Or open input deck:
        %s
""" % (active_model_name,
       P.sector.upper(), '1-element width wedge' if P.sector == 'wedge' else '90-deg quarter model',
       90.0 if P.sector == 'quarter' else float(P.wedge_angle),
       P.method.upper(), 'Eulerian' if P.method == 'cel' else 'ALE Adaptive',
       cases[0], CASE_DOC.get(cases[0], ''),
       cae_path, os.path.join(workdir, 'sc_' + P.method + '_' + cases[0] + '.inp')))
        else:
            report.banner('WHAT TO EXTRACT', level=1)
            print("""
  abaqus python lib/postproc/history.py sc_%s_%s.odb CAISSONRP curve_%s.csv

  Plot resistance against depth for case J. That is your jacked installation
  curve, and it is the reference every suction case should be read against:
  at the depth where suction takes over, the force the caisson needs is exactly
  the resistance from curve J.

  Then plot depth against time for cases S and S2. Penetration rate under a
  fixed suction is an outcome of the model, and its shape tells you whether the
  caisson is accelerating (resistance falling away -- check for plug failure) or
  stalling (resistance growing faster than the applied force).
""" % (P.method, cases[0], cases[0]))
    finally:
        report.stop_log(tee)


main()
