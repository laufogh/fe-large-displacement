# Suction Caisson Installation Benchmark

`examples/suction_caisson.py` models the installation of a laboratory-scale suction caisson into sand through two sequential phases: a displacement-controlled jacked penetration phase followed by a suction-assisted penetration phase.

---

## 1. Problem Overview & Geometry

A cylindrical steel caisson (outer radius $R = 0.10\text{ m}$, skirt length $L = 0.15\text{ m}$, wall thickness $t = 2\text{ mm}$, lid thickness $t_{\text{lid}} = 5\text{ mm}$) is installed into a deep soil deposit ($R_{\text{soil}} = 5R$, $D_{\text{soil}} = 4L$).

```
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
```

### Installation Phases

1. **Phase 1 (Jacked):** The caisson is pushed downwards at a constant velocity (`ind_vel = 0.20 m/s`, smoothly ramped) to `jack_depth = 0.045 m`.
2. **Phase 2 (Suction-Assisted):** Pumping water from the interior cavity reduces internal pressure by $\Delta p = 20\text{ kPa}$, producing a net downward force $F = \Delta p \cdot A_{\text{sector}}$ on the caisson lid. In this phase, velocity control is deactivated and the caisson penetrates under the applied suction load.

### Key Modelling Limitation

> **Total-Stress / Dry Formulation — Seepage Gradient Omission**
>
> This benchmark applies suction solely as a resultant downward force on the lid. It does **not** model the transient upward pore-water seepage gradient through the internal soil plug.
>
> In reality, upward hydraulic seepage loosens the plug, significantly reduces effective stress at the skirt tip, and decreases internal skirt friction. Omitting seepage causes total-stress models to **over-predict** the suction required for installation. Capturing the hydraulic mechanism requires a coupled hydro-mechanical pore-fluid formulation (`*Soils, consolidation` in Standard or a coupled VUMAT in Explicit; see the [Reading List](#reading-list) below).

---

## 2. Sector & Formulation Options

The script supports flexible sector slices and finite element formulations:

### Sector Representation (`FLD_SECTOR`)

- **`wedge` (default):** Narrow sector (subtended angle `wedge_angle = 5.0 deg`) with 1 element across the width (`n_circ_elem = 1`). Boundary conditions use a cylindrical datum coordinate system with tangential roller constraints ($u_2 = 0$) on both radial cut planes. Enables rapid execution and mesh inspection.
- **`quarter`:** 90-degree quarter model ($x \ge 0, y \ge 0$) with standard Cartesian symmetry planes ($X_{\text{symm}}$ on $x=0$, $Y_{\text{symm}}$ on $y=0$).

### Numerical Formulation (`FLD_METHOD`)

- **`cel` (default, Coupled Eulerian-Lagrangian):** The soil is modelled as a fixed Eulerian domain (`EC3D8R` elements) with a void region ($H = 0.8 L$) above the initial mudline. Soil material is tracked via Eulerian Volume Fractions (`EVF`), allowing continuous flow around the skirt tip without mesh tangling. The rigid caisson interacts with Eulerian material via general contact penalty formulation.
- **`ale` (Arbitrary Lagrangian-Eulerian):** Lagrangian soil domain (`C3D8R` elements) with two disjoint adaptive mesh domains (`ALE_Tip` around the skirt tip and `ALE_Plug` inside the soil plug) smoothed dynamically each increment.

---

## 3. Structural & Mesh Architecture

### Rigid Caisson Representation

- The caisson skirt and lid are modelled as solid bodies constrained by an assembly-level **`*Rigid Body`** constraint (`refPointAtCOM=ON`).
- Governed via a Reference Point (`CaissonRP`) located at $(0, 0, L + t_{\text{lid}}/2)$ with rotational and transverse translations fixed (`CaissonGuide`: $u_1 = u_2 = ur_1 = ur_2 = ur_3 = 0$).
- Mass and rotary inertia are automatically computed from the assigned steel density.

### Structured 4-Zone Radial & 3-Layer Depth Mesh

The soil domain is partitioned for 100% structured, mapped 8-node hex meshing (`EC3D8R` / `C3D8R`):

1. **Radial Partitioning:**
   - **Zone 1 (Core Plug, $0 \le r \le R - 5t$):** Single radial bias from $R - 5t$ inward to the center axis.
   - **Zone 2 (Inner Skirt Band, $R - 5t \le r \le R$):** Uniform fine element size (`seed_fine = 0.004 m`).
   - **Zone 3 (Outer Skirt Band, $R \le r \le R + 5t$):** Uniform fine element size (`seed_fine = 0.004 m`).
   - **Zone 4 (Far Outer Soil, $R + 5t \le r \le R_s$):** Single radial bias from $R + 5t$ outward to domain boundary (`seed_coarse = 0.020 m`).

2. **Depth Partitioning:**
   - **Void Layer ($Z \in [0, H]$):** Uniform fine vertical elements (`seed_fine = 0.004 m`).
   - **Penetration Layer ($Z \in [-1.5L, 0]$):** Uniform fine vertical elements (`seed_fine = 0.004 m`).
   - **Deep Subsoil ($Z \in [-D_s, -1.5L]$):** Smooth single vertical bias coarsening down to `seed_coarse = 0.020 m` at the encastre base.

---

## 4. Execution & Parameters

### Running the Example

Run from the repository root:

```bat
abaqus cae noGUI=examples/suction_caisson.py
```

By default, `submit=False` (`FLD_SUBMIT=0`), which purges any lingering models, builds the single CAE model database (`suction_caisson.cae`), generates the complete `.inp` deck, and runs 7 automated verification checks without solving.

### Cases

- **`S` (default):** Jacked to `jack_depth = 0.045 m`, then suction-assisted to `final_depth = 0.140 m`.
- **`J`:** Jacked only to `final_depth = 0.140 m` (reference resistance curve).
- **`S2`:** Jacked to `jack_depth`, then twice the suction ($\Delta p = 40\text{ kPa}$).

### Configuration via Environment Variables

```bat
set FLD_SECTOR=wedge       :: wedge (1-element width) | quarter (90-deg)
set FLD_WEDGE_ANGLE=5.0    :: wedge sector angle in degrees
set FLD_METHOD=cel         :: cel (Eulerian) | ale (ALE adaptive)
set FLD_CASE=S             :: S | J | S2
set FLD_SUBMIT=1           :: 1 = submit analysis job; 0 = build/inspect only
```

---

## 5. Reading List

The script [`suction_caisson.py`](suction_caisson.py) is a dry, total-stress introduction. These papers cover the next steps: coupled pore-fluid seepage, installation effects, and cyclic response. BibTeX entries are in [`suction_caisson.bib`](suction_caisson.bib).

Read in this order:

1. **Staubach et al. (2020)** — installation in sand.  
   Impact driving and jacking in CEL with hypoplasticity, drained or partially drained. Quarter model. Pore pressure carried in the constitutive subroutine. The wished-in-place assumption is conservative in medium dense sand and unconservative in dense sand.  
   *Staubach, P., Machaček, J., Moscoso, M. C. and Wichtmann, T. (2020). Impact of the installation on the long-term cyclic behaviour of piles in sand: a numerical study. Soil Dynamics and Earthquake Engineering 138, 106223.*  
   <https://doi.org/10.1016/j.soildyn.2020.106223>

2. **Staubach et al. (2023)** — installation in clay, then many lateral cycles.  
   Hydro-mechanically coupled CEL, then a high-cycle accumulation model. Wished-in-place is usually conservative for rotation. Installation still changes small-rotation stiffness, which matters for a later macro-element.  
   *Staubach, P., Tschirschky, L., Machaček, J. and Wichtmann, T. (2023). Monopile installation in clay and subsequent response to millions of lateral load cycles. Computers and Geotechnics 155, 105221.*  
   <https://doi.org/10.1016/j.compgeo.2022.105221>

3. **Tschirschky et al. (2025)** — suction caisson under high-cyclic vertical load.  
   Hydro-mechanically coupled FE, hypoplasticity with intergranular strain and a high-cycle accumulation model, checked against a centrifuge test. Pore pressure governs load transfer in a storm. Drainage conditions control the long-term settlement.  
   *Tschirschky, L., Staubach, P., Machaček, J., Bienen, B. and Wichtmann, T. (2025). Numerical investigations on the long-term behaviour of suction-caisson foundations under high-cyclic loading. In Proceedings of ISFOG 2025, pp. 2048–2053.*  
   <https://doi.org/10.53243/ISFOG2025-195>

4. **Kazemi Esfeh et al. (2026)** — large-deformation hydro-mechanics in saturated sand.  
   Vibro-driving of open-ended piles, not a caisson, but the same class of model: permeability, excess pore pressure, and how the soil state evolves during penetration.  
   *Kazemi Esfeh, P., Bienen, B., Bransby, M. F. and Staubach, P. (2026). A numerical study on effects of soil permeability and vibratory parameters on vibro-driving of open-ended piles in saturated sand. Ocean Engineering 351, 124407.*  
   <https://doi.org/10.1016/j.oceaneng.2026.124407>
