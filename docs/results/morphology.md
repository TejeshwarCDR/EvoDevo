
# Morphology of the champions

Champion = milestone definition (maximum recorded fitness, lowest evaluation index). Descriptors from `evodevo.morphology.metrics.body_metrics` (registered secondary endpoint: occupied voxels, actuator fraction, symmetry, distinct materials) plus compactness = occupied / bounding-box area (EXPLORATORY). Glyphs: `.` empty, `R` rigid, `S` soft, `H` horizontal actuator, `V` vertical actuator. Rows are top to bottom as stored.

## Descriptors per arm (mean over 10 champions)

| task | arm | occupied | actuator_fraction | horizontal_symmetry | vertical_symmetry | distinct_materials | compactness | n_rigid | n_soft | n_h_act | n_v_act | ID |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Walker-v0 | direct | 14.3 | 0.32 | 0.456 | 0.424 | 4.00 | 0.599 | 2.90 | 3.40 | 3.90 | 4.10 | E1/Walker-v0/morph/direct |
| Walker-v0 | nca | 21.6 | 0.652 | 0.528 | 0.504 | 3.10 | 0.864 | 3.30 | 2.00 | 10.2 | 6.10 | E1/Walker-v0/morph/nca |
| Walker-v0 | rule_based | 21.2 | 0.736 | 0.848 | 0.656 | 2.30 | 0.958 | 1.40 | 1.40 | 14.9 | 3.50 | E1/Walker-v0/morph/rule_based |
| UpStepper-v0 | direct | 11.8 | 0.272 | 0.52 | 0.472 | 3.90 | 0.547 | 2.60 | 2.40 | 3.50 | 3.30 | E1/UpStepper-v0/morph/direct |
| UpStepper-v0 | nca | 20.4 | 0.66 | 0.52 | 0.448 | 3.00 | 0.816 | 1.20 | 2.70 | 6.50 | 10.0 | E1/UpStepper-v0/morph/nca |
| UpStepper-v0 | rule_based | 22.0 | 0.712 | 0.768 | 0.792 | 2.50 | 0.916 | 2.20 | 2.00 | 1.20 | 16.6 | E1/UpStepper-v0/morph/rule_based |
| ObstacleTraverser-v1 | direct | 13.7 | 0.3 | 0.432 | 0.464 | 3.90 | 0.592 | 2.90 | 3.30 | 3.70 | 3.80 | E1/ObstacleTraverser-v1/morph/direct |
| ObstacleTraverser-v1 | nca | 21.6 | 0.524 | 0.544 | 0.44 | 3.60 | 0.864 | 2.40 | 6.10 | 8.20 | 4.90 | E1/ObstacleTraverser-v1/morph/nca |
| ObstacleTraverser-v1 | rule_based | 23.7 | 0.852 | 0.88 | 0.744 | 2.00 | 0.988 | 0 | 2.40 | 10.4 | 10.9 | E1/ObstacleTraverser-v1/morph/rule_based |

Cells: `<ID>/<descriptor>/mean` (median, IQR etc. in `tables/e1_morphology_summary.csv`). The direct seed-6 champion on every task is the invalid generation-0 body of an all-invalid run (e1_main.md).

## Champion bodies, Walker-v0

**direct** (fitness IDs `E1/Walker-v0/morph/direct/s<seed>/champion_fitness`)

```
s0     s1     s2     s3     s4     s5     s6     s7     s8     s9
.....  V..H.  .VS..  ..SS.  .VSH.  VR.HS  ....V  HR...  HS...  .RRSS
V....  VHHV.  VRRH.  RVSV.  .VHV.  SHRS.  RR.R.  .VVH.  RRHVR  V.V..
HSSS.  .SRRH  .S.R.  V..H.  VVHV.  V.RS.  .H.VH  R.RRS  .H.S.  VHSHV
VVHRH  ..RV.  VH.RV  H...S  H.VS.  HVVV.  S..H.  SHH.S  .R...  S.SHV
...HV  ..H..  H....  VHSHH  R..R.  H..S.  R...S  V...R  SSSV.  .SV.H
8.95   10.6   10.6   10.6   10.6   10.6   -10.0  9.54   2.61   8.68
```

**nca** (fitness IDs `E1/Walker-v0/morph/nca/s<seed>/champion_fitness`)

```
s0     s1     s2     s3     s4     s5     s6     s7     s8     s9
H....  HV...  RHVRS  RHH..  RRHRV  RH...  SV.HR  HHHHH  RSRR.  RRVVV
HHHHH  SH...  .HV.V  VH.RV  RHRHR  VVVVV  VSVHR  VVV.V  HRHHH  VVHH.
HHHHH  HSHSS  VRHSV  .SVVV  RVHRV  HH..R  HHVHH  HHHHH  RHRRS  H..VV
HHHHH  HVHSH  SRHVS  SVRHV  HRHHH  VVVVV  HVHVS  VVVVV  HRHHH  SVVH.
HHHHH  SHV.V  VSH.H  HVH.H  HHHHR  RHHHH  VHVHV  HHHHH  HHR.S  VVH..
10.6   10.6   10.6   10.6   10.6   10.6   10.6   10.6   10.6   10.6
```

**rule_based** (fitness IDs `E1/Walker-v0/morph/rule_based/s<seed>/champion_fitness`)

```
s0     s1     s2     s3     s4     s5     s6     s7     s8     s9
HHHHH  .....  .....  .....  HHHHH  HVVVV  VVVVV  HHSHH  HHRHH  RRRR.
SSSSS  HHHH.  HHHHH  HHHH.  HHHHH  VVVV.  VVVVV  HHSHH  HRRRH  HHHHH
RRSRR  HHHS.  HHHHH  HHSH.  HHHHH  VVSV.  VVVVV  HHSHH  HHSHH  HHSHH
HHRHH  HHHH.  HHHHH  H.HH.  HHHHH  HRVV.  VVVVV  HHHHH  HHHHH  HHHHH
HHHHH  HHHH.  HHHHH  HHHH.  HHHHH  HVVH.  H....  HHHHH  .....  HHHHH
10.6   10.6   10.6   10.6   10.6   10.6   10.6   10.6   10.6   10.6
```

## Champion bodies, UpStepper-v0

**direct** (fitness IDs `E1/UpStepper-v0/morph/direct/s<seed>/champion_fitness`)

```
s0     s1     s2     s3     s4     s5     s6     s7     s8     s9
.....  .H.VR  ..SVV  .VV..  .VSV.  VVSHH  ....V  .R...  HS...  ...R.
.....  .SHH.  HRSR.  .VS..  .VHHR  SH...  RR.R.  .SHHV  RRHVR  VRHS.
HS.SH  ..RS.  .H.V.  VS...  VRHV.  V....  .H.VH  HR.SV  .H.S.  ..V..
.VHRH  ..R..  VV.HV  H....  H.V..  RVH..  S..H.  ...RS  .R...  .RS..
....V  .RH..  H....  VHHH.  RSVR.  .H...  R...S  .....  SSSV.  .....
2.48   2.26   4.41   1.61   4.47   1.80   -10.0  2.84   1.57   1.59
```

**nca** (fitness IDs `E1/UpStepper-v0/morph/nca/s<seed>/champion_fitness`)

```
s0     s1     s2     s3     s4     s5     s6     s7     s8     s9
SVVVV  SHHSH  .S.S.  RHRVR  HH.SH  HVVV.  .HVHV  SSVHV  ..VV.  VVH..
.VVVV  HVVVH  VHVHV  H.HHR  .HHHH  VVVVR  HVHVS  RHSVH  V.VVV  H.RVV
VVVVV  HSS..  VRVHS  .SHRV  S..S.  VHHVV  V.HV.  SVHVH  VVVV.  VVVVH
V.V.V  HVHSH  SVH..  RHRVV  HHHHH  V.HVV  VHVHV  HSVHV  VVV..  H...V
V.V.V  SHVHV  VSHVH  H.SVH  ...S.  V.VHV  .HVSV  VHSVS  VHHH.  V.RVV
4.56   4.26   3.61   3.85   3.07   4.82   8.55   3.74   3.90   4.10
```

**rule_based** (fitness IDs `E1/UpStepper-v0/morph/rule_based/s<seed>/champion_fitness`)

```
s0     s1     s2     s3     s4     s5     s6     s7     s8     s9
VVVVV  VVVV.  RRRR.  VVVVV  VVVVV  .....  VVVVV  VVVVV  VVSVV  SVVVS
VVHVV  VVVV.  RRRR.  VVVVV  VVVVV  HHHHH  VVVVV  VVVVV  VVSVV  VVVVV
VVVVV  VVVVS  R.SV.  VVSVV  VSSVV  SSSVV  VVHVV  SSSVV  VVSVV  VVVVV
VVVVV  VVVV.  RRRR.  VVVVV  VVVVV  ...HH  VVV..  VVVVV  RVSVV  VVVVV
VVVV.  VVVV.  RRRR.  R....  VVVVV  HHHVV  VVVV.  R....  RRSVV  SVVVS
2.80   2.41   1.48   4.68   2.36   2.94   3.65   2.64   2.41   3.04
```

## Champion bodies, ObstacleTraverser-v1

**direct** (fitness IDs `E1/ObstacleTraverser-v1/morph/direct/s<seed>/champion_fitness`)

```
s0     s1     s2     s3     s4     s5     s6     s7     s8     s9
.....  .SV..  ..SR.  .VS..  .V.V.  VVSH.  ....V  HRR..  .SRH.  HRRSS
.....  .HH..  VHRR.  RV...  .VRHR  SH.V.  RR.R.  HHVH.  .V.H.  VSV..
HS.R.  ..RHH  .S.RV  V...H  VRHV.  V..S.  .H.VH  ..R..  .SSRV  V.SHV
.SHRH  ..RR.  VS.HV  H...S  R.VS.  HV.VS  S..H.  VHSRS  ...V.  S.SSV
....V  ..HH.  H....  VHSHH  RSVR.  .H..V  R...S  HRS..  ...SH  .SVVS
3.51   3.39   1.42   1.61   3.71   1.24   -10.0  1.79   1.05   1.28
```

**nca** (fitness IDs `E1/ObstacleTraverser-v1/morph/nca/s<seed>/champion_fitness`)

```
s0     s1     s2     s3     s4     s5     s6     s7     s8     s9
HSHHV  RHVHV  .VVVV  HHS..  HR.H.  R.RS.  SSVHR  HHHHH  .VVVV  SHSHS
RRRHH  SHVHS  HHHHH  S.HHS  .VSVV  SHSHH  RRHHR  SSHHH  HVVV.  HSRSH
SVSSV  HVHSS  VVVVV  HHS.V  VVSHH  RSR.H  .HVHH  .SSSS  VVSV.  SHSHS
.HHHR  HVHSH  HVHVR  RVHSS  RHHHH  SHSHH  HVHVH  .S.S.  VRVV.  HSRSR
.RHVS  SHV.V  SSSSS  SS.V.  HHRSH  HSHSH  R.H.S  ..SSS  V.V..  SH.H.
4.92   3.74   4.64   3.15   3.28   3.77   3.66   4.66   4.73   3.73
```

**rule_based** (fitness IDs `E1/ObstacleTraverser-v1/morph/rule_based/s<seed>/champion_fitness`)

```
s0     s1     s2     s3     s4     s5     s6     s7     s8     s9
SSSSS  HHHHH  VVVVV  SVVVV  HHHHH  .VVVV  .....  HHHHH  VVVVV  .....
SSSSS  HHHHH  VVVVV  SVVSV  HHHHH  VVVVV  HHHHH  HVVHH  VVVVV  HVVVV
HHSHH  HHSHH  VVVVV  SVVSV  HHSHH  VVSVV  HHHHH  HHSHH  VVSVV  HVSVV
HHHHH  HHHHH  VVVVV  SVVVV  HHHHH  VVVVV  HHHHH  HHHHH  VVSVV  HVVHV
HHHHH  HHHHH  VVVVV  .VVVV  HHHHH  VVVVV  HHHHH  VVVV.  VVVVV  HVVVV
2.33   2.49   2.64   2.47   2.54   4.81   4.76   3.68   2.55   4.70
```

## Monotone ablation champions (original seeds 0-4)

**Walker-v0 rule_based**

```
s0     s1     s2     s3     s4
HHHHH  .....  .....  .....  HHHHH
SSSSS  HHHH.  HHHHH  HHHH.  HHHHH
RRSRR  HHHS.  HHHHH  HHSH.  HHHHH
HHRHH  HHHH.  HHHHH  H.HH.  HHHHH
HHHHH  HHHH.  HHHHH  HHHH.  HHHHH
```

**Walker-v0 rule_based_monotone**

```
s0     s1     s2     s3     s4
HHHHH  H....  .....  .....  HHHH.
HHHHH  HHHHH  HHHHH  HHHHH  HHHHH
HHHHH  HHHHH  HHHHH  HHVHH  HHHHH
HHHHH  HHHHH  HHHHH  HHHHH  HHHHH
HHSHH  HHHHH  HHHHH  HHHHH  HHHHH
```

**UpStepper-v0 rule_based**

```
s0     s1     s2     s3     s4
VVVVV  VVVV.  RRRR.  VVVVV  VVVVV
VVHVV  VVVV.  RRRR.  VVVVV  VVVVV
VVVVV  VVVVS  R.SV.  VVSVV  VSSVV
VVVVV  VVVV.  RRRR.  VVVVV  VVVVV
VVVV.  VVVV.  RRRR.  R....  VVVVV
```

**UpStepper-v0 rule_based_monotone**

```
s0     s1     s2     s3     s4
VVVVV  HHH..  VVVVV  .VVVV  VVVVV
VVVVV  HHH..  VVVVV  VVV.V  VVVVV
VVVVV  ..S..  VVSVV  VVVVV  VVVVV
VVVVV  HHR..  VVVVV  VVVVV  VVVVV
VVVVV  HHH..  .....  V....  VVVVV
```

## Figures
- fig08a/b/c: champion bodies per task (rows = arms, columns = seeds; colours: dark grey rigid, light grey soft, orange horizontal actuator, light blue vertical actuator).
- fig09: mean material composition of champions per arm.
