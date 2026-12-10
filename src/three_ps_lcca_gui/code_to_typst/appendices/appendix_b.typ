// Appendix text of the LCCA report (code_to_typst/appendices_typst.py adds
// it). First converted from the earlier LaTeX report with pandoc; edit here.

#heading(level: 1, numbering: none)[Appendix B: Calculation methodology]
<appendix-b-calculation-methodology>
This chapter presents the calculation method and equations used for cost calculations.
The glossary for the terms used in the equations are mentioned below.

- $A_(D i)$ = Accident distribution

- $A_(N e)$ = Number of accidents for each vehicle type

- $A_(T n)$ = Total number of accidents in the stipulated time

- $C_(D i)$ = Distance related cost

- $C F_D$ = Distance related congestion factor

- $C F_T$ = Time related congestion factor

- $C_(T i)$ = Time related cost

- $D C_m$ = Duration of construction in months

- $D_(m a)$ = Number of equipment usage days

- $D_(w m)$ = Number of working days in a month

- $D i$ = Distance travelled for transportation of material

- $E F_m$ = Emission factor for materials

- $E F_(m a)$ = Emission factor for energy consumption

- $E F_(t p)$ = Emission factor for transportation

- $E F_v$ = Vehicular emission factor

- $E_(V D)$ = Vehicle damage cost

- $E_(V i)$ = Economic cost of injury

- $Q_(r m)$ = Quantity of recycle material

- $R E_c$ = Recycling cost

- $T_(A T)$ = Additional travel time

- $T_(V P)$ = Time value

- $V\/C$ = Volume-Capacity ratio

- $V_(C D)$ = Vehicle counts per day

- $upright(A C)$ = Accident cost

- $upright(C C)$ = Cargo capacity

- $upright(C F U)$ = Price of fuel

- $upright(C H C)$ = Commodity holding cost

- $upright(C O F)$ = Conversion factor

- $upright(C R)$ = Crash rate

- $upright(C W)$ = Crew cost

- $upright(D C)$ = Depreciation cost

- $upright(D_(c f))$ = Demolition and disposal cost

- $upright(D_(c r))$ = Demolition and disposal cost for reconstruction

- $upright(D C_y)$ = Duration of construction (years)

- $upright(D F_(E C))$ = Emission cost for end-of-life demolition

- $upright(D R_(E C))$ = Emission cost for demolition during reconstruction

- $upright(E O L)$ = Engine oil consumption

- $upright(E O L C)$ = Engine oil cost

- $upright(E O L_P)$ = Engine oil price

- $upright(F_C)$ = Fuel cost

- $upright(F C_(C B))$ = Fuel consumption petrol

- $upright(F C_(C S))$ = Fuel consumption diesel

- $upright(F L)$ = Fall

- $upright(F X C)$ = Fixed cost

- $upright(G)$ = Grease consumption

- $upright(G C)$ = Grease cost

- $upright(G_P)$ = Grease price

- $I$ = Interest rate

- $upright(I C)$ = Initial construction cost

- $upright(I R)$ = Investment ratio

- $upright(L C)$ = Maintenance labour cost

- $upright(M I c)$ = Major inspection cost

- $upright(M R_c)$ = Major repair cost

- $upright(M R_(E C))$ = Major repair emission cost

- $n$ = Design life (years)

- $upright(N P)$ = New vehicle cost

- $upright(O_(A v g))$ = Average occupancy of a vehicle

- $upright(O L)$ = Other oil consumption

- $upright(O L C)$ = Other oil cost

- $upright(O L_P)$ = Other oil price

- $upright(P_(I C))$ = Percentage of initial construction cost

- $upright(P_(I E C))$ = Percentage of initial carbon emission

- $upright(P M c)$ = Periodic maintenance cost

- $upright(P M_(E C))$ = Periodic maintenance emission cost

- $upright(P T)$ = Passenger time cost

- $upright(P W F)$ = Present Worth Factor

- $upright(P W R)$ = Power weight ratio

- $Q$ = Quantity of material

- $r$ = Discount rate

- $R$ = Rate of material

- $upright(R C_(B E))$ = Replacement cost of bearing and expansion joint

- $upright(R C N)$ = Reconstruction cost

- $upright(R D)$ = Rerouting distance

- $upright(R E C_(E C))$ = Reconstruction emission cost

- $upright(R G)$ = Roughness

- $upright(R I_c)$ = Routine inspection cost

- $upright(R)$ = Rate of recycle material

- $upright(R S)$ = Rise

- $upright(R U C)$ = Road user cost

- $upright(S P)$ = Spare part cost

- $upright(T C)$ = Time cost

- $upright(T Y C)$ = Tyre cost

- $upright(T C e)$ = Cost of each tyre

- $upright(T C R)$ = Time cost for reconstruction

- $upright(T L)$ = Tyre life

- $upright(T N)$ = Number of tyres

- $upright(U P D)$ = Utilisation per day

- $upright(V O C)$ = Vehicle operating cost

- $upright(V O T)$ = Value of time cost

- $upright(W)$ = Width of carriageway

- $upright(W P I)$ = Wholesale price index

- $upright(W Z M)$ = Work zone multiplier

- $x$ = Periodic interval (years)

- $upright(A D T)$ = Average daily traffic

- $upright(I E C)$ = Initial emission cost

- $upright(I A E C)$ = Initial carbon emission cost from on-site activities

- $upright(I E T C)$ = Initial carbon emission cost due to transportation of material

- $upright(S C C)$ = Social cost of carbon

- $upright(V E C)$ = Vehicular emission cost

- $upright(I A E C)$ = Initial on-site emission cost

- $upright(E C R)$ = Energy consumption rate

- $H$ = Average machinery hours per day

- $D_(m a)$ = Number of equipment usage days

- $E F_(m a)$ = Emission factor for machinery energy use

#heading(level: 2, numbering: none)[B.1 Initial Cost]
<b.1-initial-cost>
#heading(level: 3, numbering: none)[B.1.1 Economic cost]
<b.1.1-economic-cost>
Initial construction cost
$ I C = sum_(i = 1)^n Q_i times R_i $

Time cost
$ T C = I C times I times D C_y times I R $

#heading(level: 3, numbering: none)[B.1.2 Social cost]
<b.1.2-social-cost>
Road user cost during construction
$ R U C_(c n) = V O C_(c n) + V O T_(c n) + A C_(c n) $
$ V O C_(c n) = D_(w m) times D C_m times R D times [sum_(j = 1)^o {\( C_(T i) \)_j times \( V_(C D) \)_j times \( C F_T \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C_(D i) \)_k times \( V_(C D) \)_k times \( C F_D \)_k times \( W P I_(D i) \)_k}] $

Distance related costs
$ F_(C p) = C F U_(P e) times F C_(C S) $
$ F_(C d) = C F U_(D i) times F C_(C B) $
$ F_C = C F U times F C $

#figure(
  align(center)[#table(
    columns: 2,
    align: (left,left,),
    [Small and Big Car], [$F C_(C S) = 30 + 844.085 / V + 0.003 V^2 +\(0.001 times R G\)+\(0.3414 times R S\)-\(0.2225 times F L\)$ \
    $F C_(C B) = 35 + 983.503 / V + 0.003 V^2 +\(0.002 times R G\)+\(0.339 times R S\)-\(0.4785 times F L\)$],
    [Two-wheeler], [$F C = 2.704 + 439.656 / V + 0.00349 V^2 +\(0.000157 times R G\)+\(0.3642 times R S\)-\(0.2709 times F L\)$],
    [Buses], [$F C = 34.23 + 4054.42 / V + 0.02149 V^2 +\(0.001246 times R G\)+\(3.4557 times R S\)-\(1.8454 times F L\)$],
    [LCV], [$F C_(C B) = 22.504 + 1708.244 / V + 0.02591 V^2 +\(0.001612 times R G\)+\(5.6863 times R S\)-\(0.8744 times F L\)$],
    [HCV], [$F C_(C B) = 50.0 + 8049.955 / V + 0.012 V^2 +\(0.005 times R G\)+\(4.565 times R S\)-\(4.904 times F L\)-\(7.285 times P W R\)$],
    [MCV], [$F C_(C B) = 90.0 + 14489.919 / V + 0.0216 V^2 +\(0.01 times R G\)+\(8.217 times R S\)-\(8.8272 times F L\)-\(13.113 times P W R\)$],
  )]
  , caption: [Fuel Consumption equations for different vehicles]
  , kind: table
  )

#figure(
  align(center)[#table(
    columns: 2,
    align: (left,left,),
    [Small Car], [$V = 81.19 -\(0.7892 times R F\)-\[0.001891 times\(R G - 2000\)\]$],
    [Big Car], [$V = 81.92 -\(0.7963 times R F\)-\[0.001915 times\(R G - 2000\)\]$],
    [Two-wheeler], [$V = 59.71 -\(0.7892 times R F\)-\[0.001891 times\(R G - 2000\)\]$],
    [Buses], [$V = 54.23 -\(0.4111 times R F\)-\[0.00098 times\(R G - 2000\)\]$],
    [LCV], [$V = 57.41 -\(0.5119 times R F\)-\[0.00102 times\(R G - 2000\)\]$],
    [HCV], [$V = 96.52 -\(0.5040 times R F\)-\[0.00100 times\(R G - 2000\)\]$],
    [MCV], [$V = 44.79 -\(0.3994 times R F\)-\[0.00079 times\(R G - 2000\)\]$],
  )]
  , caption: [Speed equations for different vehicles]
  , kind: table
  )

#block[
#emph[\(Note: This table of equation is only for two lane road)]

]
$ S P = frac(S P, N P) times N P $

#figure(
  align(center)[#table(
    columns: 2,
    align: (left,left,),
    [Small Car], [$frac(S P, N P) = 0.0075 times\(R G - 2000\)times 10^(- 5)$],
    [Big Car], [$frac(S P, N P) = 0.0045 times\(R G - 2000\)times 10^(- 5)$],
    [Two-wheeler], [$frac(S P, N P) =\[- 55.879 +\(0.024 times R G\)\]times 10^(- 5)$],
    [Buses], [$frac(S P, N P) = e^(- 9.7871 +\(0.007373 times R F\)+\(0.0000723 times R G\)+ 1.925 / W)$],
    [LCV], [$frac(S P, N P) = e^(- 10.5615 +\(0.000141 times R G\)+ 3.493 / W)$],
    [HCV and MCV], [$frac(S P, N P) = e^(- 9.492638 +\(0.0001413 times R G\)+ 3.493 / W)$],
  )]
  , caption: [Spare part to New vehicle cost ratio for different vehicles]
  , kind: table
  )

$ L C = a times S P $
#emph[a for small car and big car = 1.79934, Two-wheeler = 0.5498, Buses = 1.1781, LCV = 0.85773, HCV and MCV = 0.7912]

$ T C = frac(T C_e times T N, T L) $

#figure(
  align(center)[#table(
    columns: 2,
    align: (left,left,),
    [Small and big car], [$T L = 68771 -\(147.9 times R F\)-\(26.72 times R G\/W\)$],
    [Two-wheeler], [$T L = 47340 -\(101.8 times R F\)-\(18.39 times R G\/W\)$],
    [Buses], [$T L = 38519 -\(389.52 times R F\)-\(1.32 times R G\)+\(983.829 times W\)$],
    [LCV], [$T L = 22382 -\(375.3 times R F\)-\(1.037 times R G\)+\(3817 times W\)$],
    [HCV], [$T L = 24662 -\(413.6 times R F\)-\(1.142 times R G\)+\(4205 times W\)$],
    [MCV], [$T L = 23726 -\(398 times R F\)-\(1.0099 times R G\)+\(4046 times W\)$],
  )]
  , caption: [Tyre Life equations for different vehicles]
  , kind: table
  )

$ E O L C = E O L times E O L_P times 10^(- 3) $

#figure(
  align(center)[#table(
    columns: 2,
    align: (left,left,),
    [Small and big car], [$E O L = 1.8807 +\(0.036615 times R F\)+\(0.000578 times R G\/W\)$],
    [Two-wheeler], [$E O L = 0.405 +\(0.007899 times R F\)+\(0.000125 times R G\/W\)$],
    [Buses], [$E O L = 0.4303 +\(0.001494 times R F\)+\(0.0007885 times R G\/W\)$],
    [LCV], [$E O L = 0.80679 +\(0.019496 times R F\)+\(0.0001297 times R G\/W\)$],
    [HCV], [$E O L = 1.0277 +\(0.02495 times R F\)+\(0.0001782 times R G\/W\)$],
    [MCV], [$E O L = 1.3826 +\(0.03348 times R F\)+\(0.002319 times R G\/W\)$],
  )]
  , caption: [Engine oil consumption for different vehicles]
  , kind: table
  )

$ O L C = O L times O L P times 10^(- 4) $

#figure(
  align(center)[#table(
    columns: 2,
    align: (left,left,),
    [Small and big car and two-wheeler], [$O L = 1.631 +\(0.05167 times R F\)+\(0.001867 times R G\/W\)$],
    [Buses], [$O L = 3.3201 +\(0.002889 times R F\)+\(0.0008217 times R G\)-\(0.3295 times W\)$],
    [LCV], [$O L = 2.0415 +\(0.0001058 times R G\)$],
    [HCV and MCV], [$O L = 5.1037 +\(0.0002646 times R G\)$],
  )]
  , caption: [Other oil consumption equations for different vehicles]
  , kind: table
  )

$ G C = G times G_P times 10^4 $

#figure(
  align(center)[#table(
    columns: 2,
    align: (left,left,),
    [Small car, big car and two-wheeler], [$G = 2.816 +\(0.2007 times R F\)$],
    [Buses], [$G = 4.992 +\(0.03376 times R F\)+\(0.3634 times W\)$],
    [LCV], [$G = 0.3661 +\(0.0283 times R F\)+\(0.000251 times R G\)$],
    [HCV and MCV], [$G = 0.9153 +\(0.0707 times R F\)+\(0.000627 times R G\)$],
  )]
  , caption: [Grease consumption equations for different vehicles]
  , kind: table
  )

#strong[Time related costs]

$ F X C = frac(b, U P D) $
#emph[b for small car and big car = 395.65, Two-wheeler = 24.32, Buses = 772.89, LCV = 723.80, HCV = 924.28, MCV = 1238.26]

#figure(
  align(center)[#table(
    columns: 2,
    align: (left,left,),
    [Small car], [$U P D = 6.7127 times V$],
    [Big Car], [$U P D = 6.7378 times V$],
    [Two-wheeler], [$U P D = 2.119 times V$],
    [Buses], [$U P D = 22.7134 +\(12.2569 times V\)$],
    [LCV], [$U P D = 28.807 +\(2.1836 times V\)$],
    [HCV], [$U P D = 55.6719 +\(4.22 times V\)$],
    [MCV], [$U P D = 77.7233 +\(5.8915 times V\)$],
  )]
  , caption: [Utilisation per day equations for different vehicles]
  , kind: table
  )

$ D C = frac(c, U P D) $
#emph[c for small and big cars = 42.83, Two-wheeler = 4.26, Buses = 221, LCV = 120.9, HCV = 154.54 and MCV = 238.54]

For Car and Two wheelers,
$ P T = d / V $

For Buses,
$ P T = frac(d, U P D) $
#emph[d for small and big car = 328.06, Two-wheeler = 70.29, Buses = 15509.8]

#emph[\(Note: This equation is only for two lane road)]

$ C W = frac(e, U P D) $
#emph[e for Buses = 3775.3, LCV = 900, HCV = 1500 and MCV = 1800]

$ C H C = frac(f, U P D) $
#emph[f for LCV = 71.35, HCV = 218.75, MCV = 409.28]

#emph[\(Note: This equation is only for two lane road)]

#strong[Time related congestion factors]

#figure(
  align(center)[#table(
    columns: 2,
    align: (left,left,),
    [Cars], [$C F_T = 1.087 +\(0.483 times V\/C\)$],
    [Two-wheelers], [$C F_T = 0.804 +\(0.865 times V\/C\)$],
    [Buses], [$C F_T = 0.864 +\(0.543 times V\/C\)$],
    [LCV], [$C F_T = 0.925 +\(0.573 times V\/C\)$],
    [HCV and MCV], [$C F_T = 0.878 +\(0.561 times V\/C\)$],
  )]
  , caption: [Time related congestion factor equations for different vehicles]
  , kind: table
  )

#block[
#emph[\(Note: This equation is only for two lane road)]

]
#strong[Distance related congestion factor]

#figure(
  align(center)[#table(
    columns: 2,
    align: (left,left,),
    [Cars], [$C F_D = 0.893 +\(0.259 times V\/C\)$],
    [Two-wheelers], [$C F_D = 0.917 +\(0.112 times V\/C\)$],
    [Buses], [$C F_D = 0.800 +\(1.1 times V\/C\)$],
    [LCV], [$C F_D = 0.9 +\(1.0 times V\/C\)$],
    [HCV], [$C F_D = 0.925 +\(0.482 times V\/C\)$],
    [MCV], [$C F_D = 0.900 +\(1.4 times V\/C\)$],
  )]
  , caption: [Distance related congestion factor equations for different vehicles ]
  , kind: table
  )

#block[
#emph[\(Note: This equation is only for two lane road)]

]
$ V O T_(c n) = D_(w m) times D C_m times T_(A T) times [sum_(j = 1)^o {\( T_(V P) \)_j times \( V_(C D) \)_j times \( O_(A v g) \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C H C_T \)_k times \( V_(C D) \)_k times \( W P I_(D i) \)_k}] $

$ A C_(c n) = A_(T n) times [sum_(j = 1)^o {\( E_(V i) \)_j times \( A_(D i) \)_j times \( W P I_(m e) \)_j} + sum_(k = 1)^p {\( E_(V D) \)_k times \( A_(N e) \)_k times \( W P I_(s p) \)_k}] $

$ A_(T n) = D_(w m) times D C_m times C R times W Z M times R D times 10^(- 6) $

#heading(level: 3, numbering: none)[B.1.3 Environmental cost]
<b.1.3-environmental-cost>
- Embodied carbon emission cost during construction
  $ I E C = S C C times sum_(j = 1)^o [Q_j times \( C O F \)_j times \( E F_m \)_j] $

- Vehicular emission cost during construction due to rerouting
  $ V E C = S C C times D_(w m) times D C_m times R D times sum_(k = 1)^p [A D T_k times \( E F_v \)_k] $

- Carbon emissions from on-site activities during construction
  $ I A E C = S C C times sum_(j = 1)^o [\( E C R \)_j times \( H \)_j times \( D_(m a) \)_j times \( E F_(m a) \)_j] $

- Carbon emission cost due to transportation of construction material
  $ I E T C = S C C times sum_(j = 1)^o [Q_j times D i_j times \( E F_(t p) \)_j] $

#heading(level: 2, numbering: none)[B.2 Use Stage Cost]
<b.2-use-stage-cost>
#heading(level: 3, numbering: none)[B.2.1 Economic cost]
<b.2.1-economic-cost>
- #strong[Routine Inspection cost]
  $ R I_c = upright(P W F) times P_(I c s) $
  $ upright(P W F) = sum_(i = 1)^(upright(i n t) (n / x) - 1) frac(\(1 + f\)^(i x), \(1 + r\)^(i x)) $

- #strong[Periodic maintenance cost]
  $ P M_c = upright(P W F) times P_(I C m) $

- #strong[Major repair cost]
  $ M R_c = upright(P W F) times P_(I C r) $

- #strong[Major inspection cost]
  $ M I_c = upright(P W F) times P_(I C i) $

- #strong[Replacement cost of bearings and expansion joints]
  $ R C_(B E) = upright(P W F) times P_(S C r) $

#heading(level: 3, numbering: none)[B.2.2 Social cost]
<b.2.2-social-cost>
- #strong[Road user cost due to rerouting during major repairs]
  $ R U C_(m r) = V O C_(m r) + V O T_(m r) + A C_(m r) $
  $ V O C_(m r) = upright(P W F) times D_(w m) times D C_m times R D [sum_(j = 1)^o {\( C_(T i) \)_j times \( V_(C D) \)_j times \( C F_T \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C_(D i) \)_k times \( V_(C D) \)_k times \( C F_D \)_k times \( W P I_(D i) \)_k}] $
  (Refer to table B-1 to B-16 to calculate distance and time related costs for VOC)
  $ V O T_(m r) = upright(P W F) times D_(w m) times D C_m times T_(A T) [sum_(j = 1)^o {\( T_(V P) \)_j times \( V_(C D) \)_j times \( O_(A v g) \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C H C_T \)_k times \( V_(C D) \)_k times \( W P I_(D i) \)_k}] $
  $ A C_(m r) = upright(P W F) times A_(T n) [sum_(j = 1)^o {\( E_(V i) \)_j times \( A_(D i) \)_j times \( W P I_(m e) \)_j} + sum_(k = 1)^p {\( E_(V D) \)_k times \( A_(N e) \)_k times \( W P I_(s p) \)_k}] $

- #strong[Road user cost due to rerouting during major repairs]
  $ R U C_(r b e) = V O C_(r b e) + V O T_(r b e) + A C_(r b e) $
  $ V O C_(r b e) = upright(P W F) times D_(w m) times D C_m times R D [sum_(j = 1)^o {\( C_(T i) \)_j times \( V_(C D) \)_j times \( C F_T \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C_(D i) \)_k times \( V_(C D) \)_k times \( C F_D \)_k times \( W P I_(D i) \)_k}] $
  (Refer to table B-1 to B-16 to calculate distance and time related costs for VOC)
  $ V O T_(r b e) = upright(P W F) times D_(w m) times D C_m times T_(A T) [sum_(j = 1)^o {\( T_(V P) \)_j times \( V_(C D) \)_j times \( O_(A v g) \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C H C_T \)_k times \( V_(C D) \)_k times \( W P I_(D i) \)_k}] $
  $ A C_(r b e) = upright(P W F) times A_(T n) [sum_(j = 1)^o {\( E_(V i) \)_j times \( A_(D i) \)_j times \( W P I_(m e) \)_j} + sum_(k = 1)^p {\( E_(V D) \)_k times \( A_(N e) \)_k times \( W P I_(s p) \)_k}] $

#heading(level: 3, numbering: none)[B.2.3 Environmental cost]
<b.2.3-environmental-cost>
- Carbon emission cost due to periodic maintenance
  $ P M_(E C) = upright(P W F) times P_(I E C p) $

- Carbon emission cost due to major repairs
  $ M R_(E C) = upright(P W F) times P_(I E C m) $

- Carbon emission due to rerouting of vehicles during major repairs
  $ V E C_(M R) = upright(P W F) times upright(S C C) times D_(w m) times D C_m times R D times sum_(k = 1)^p [\( A D T \)_k times \( E F_v \)_k] $

- Carbon emission cost due to replacement of bearings and expansion joints
  $ R C_(B E E) = upright(P W F) times P_(I E S r) $

- Carbon emission due to rerouting of vehicles during replacement of bearings and expansion joints
  $ V E C_(R E) = upright(P W F) times upright(S C C) times D_(w m) times D C_m times R D times sum_(k = 1)^p [\( A D T \)_k times \( E F_v \)_k] $

#heading(level: 2, numbering: none)[B.3 End-of-Life Stage Cost Calculation]
<b.3-end-of-life-stage-cost-calculation>
#heading(level: 3, numbering: none)[B.3.1 Economic cost]
<b.3.1-economic-cost>
- #strong[Demolition and disposal cost for reconstruction]
  $ D_(c r) = upright(P W F) times P_(I C d) $

- #strong[Reconstruction cost]
  $ upright(R C N) = upright(P W F) times upright(I C) $

- #strong[Time cost for reconstruction of bridge]
  $ upright(T C R) = #scale(x: 120%, y: 120%)[$\|$] upright(P W F) times upright(T C) #scale(x: 120%, y: 120%)[$\|$] $

- #strong[Demolition cost at end of life]
  $ D_(c f) = upright(P W F) times P_(I C d) $

- #strong[Recycling cost]
  $ R E_c = upright(P W F) times sum_(i = 0)^m\(R S\)_i times\(Q_(r m)\)_i $

#heading(level: 3, numbering: none)[B.3.2 Social cost]
<b.3.2-social-cost>
- #strong[Road user cost due to rerouting of vehicles during demolition for reconstruction]
  $ upright(R U C)_(d r) = upright(V O C)_(d r) + upright(V O T)_(d r) + upright(A C)_(d r) $
  $ V O C_(d r) = upright(P W F) times D_(w m) times D C_m times R D [sum_(j = 1)^o {\( C_(T i) \)_j times \( V_(C D) \)_j times \( C F_T \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C_(D i) \)_k times \( V_(C D) \)_k times \( C F_D \)_k times \( W P I_(D i) \)_k}] $
  $ V O T_(d r) = upright(P W F) times D_(w m) times D C_m times T_(A T) [sum_(j = 1)^o {\( T_(V P) \)_j times \( V_(C D) \)_j times \( O_(A v g) \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C H C_T \)_k times \( V_(C D) \)_k times \( W P I_(D i) \)_k}] $
  $ A C_(d r) = upright(P W F) times A_(T n) [sum_(j = 1)^o {\( E_(V i) \)_j times \( A_(D i) \)_j times \( W P I_(m e) \)_j} + sum_(k = 1)^p {\( E_(V D) \)_k times \( A_(N e) \)_k times \( W P I_(s p) \)_k}] $

- #strong[Road user cost due to rerouting of vehicles during reconstruction]
  $ upright(R U C)_(r e) = upright(V O C)_(r e) + upright(V O T)_(r e) + upright(A C)_(r e) $
  $ V O C_(r e) = upright(P W F) times D_(w m) times D C_m times R D [sum_(j = 1)^o {\( C_(T i) \)_j times \( V_(C D) \)_j times \( C F_T \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C_(D i) \)_k times \( V_(C D) \)_k times \( C F_D \)_k times \( W P I_(D i) \)_k}] $
  (Refer to table B-1 to B-16 to calculate distance and time related costs for VOC)
  $ V O T_(r e) = upright(P W F) times D_(w m) times D C_m times T_(A T) [sum_(j = 1)^o {\( T_(V P) \)_j times \( V_(C D) \)_j times \( O_(A v g) \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C H C_T \)_k times \( V_(C D) \)_k times \( W P I_(D i) \)_k}] $
  $ A C_(r e) = upright(P W F) times A_(T n) [sum_(j = 1)^o {\( E_(V i) \)_j times \( A_(D i) \)_j times \( W P I_(m e) \)_j} + sum_(k = 1)^p {\( E_(V D) \)_k times \( A_(N e) \)_k times \( W P I_(s p) \)_k}] $

- #strong[Road user cost due to rerouting of vehicles during demolition at the end of life]
  $ upright(R U C)_(d f) = upright(V O C)_(d f) + upright(V O T)_(d f) + upright(A C)_(d f) $
  $ V O C_(d f) = upright(P W F) times D_(w m) times D C_m times R D [sum_(j = 1)^o {\( C_(T i) \)_j times \( V_(C D) \)_j times \( C F_T \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C_(D i) \)_k times \( V_(C D) \)_k times \( C F_D \)_k times \( W P I_(D i) \)_k}] $
  (Refer to table B-1 to B-16 to calculate distance and time related costs for VOC)
  $ V O T_(d f) = upright(P W F) times D_(w m) times D C_m times T_(A T) [sum_(j = 1)^o {\( T_(V P) \)_j times \( V_(C D) \)_j times \( O_(A v g) \)_j times \( W P I_(T i) \)_j} + sum_(k = 1)^p {\( C H C_T \)_k times \( V_(C D) \)_k times \( W P I_(D i) \)_k}] $
  $ A C_(d f) = upright(P W F) times A_(T n) [sum_(j = 1)^o {\( E_(V i) \)_j times \( A_(D i) \)_j times \( W P I_(m e) \)_j} + sum_(k = 1)^p {\( E_(V D) \)_k times \( A_(N e) \)_k times \( W P I_(s p) \)_k}] $

#heading(level: 3, numbering: none)[B.3.3 Environmental cost]
<b.3.3-environmental-cost>
#strong[Carbon Emission Cost]

- Carbon emission cost due to demolition and disposal for reconstruction
  $ upright(D R)_(upright(E C)) = upright(P W F) times P_(upright(I E C d)) $

- Carbon emission cost due to rerouting of vehicles during demolition for reconstruction
  $ upright(V E C)_(upright(D R)) & = upright(P W F) times upright(S C C) times D_(w m) times upright(D C)_m times upright(R D)\
   & quad times sum_(k = 1)^p\(upright(A D T)\)_k thin\(upright(E F)_v\)_k $

- Carbon emission cost due to reconstruction
  $ upright(R E C)_(upright(E C)) = upright(P W F) times upright(I E C) $

- Carbon emission cost due to rerouting of vehicles during reconstruction
  $ upright(V E C)_(upright(R E C)) & = upright(P W F) times upright(S C C) times D_(w m) times upright(D C)_m times upright(R D)\
   & quad times sum_(k = 1)^p\(upright(A D T)\)_k thin\(upright(E F)_v\)_k $

- Carbon emission cost due to demolition and disposal at end of life
  $ upright(D F)_(upright(E C)) = upright(P W F) times P_(upright(I E C d)) $

- Carbon emission cost due to rerouting of vehicles during demolition at end of life
  $ upright(V E C)_(upright(D F)) & = upright(P W F) times upright(S C C) times D_(w m) times upright(D C)_m times upright(R D)\
   & quad times sum_(k = 1)^p\(upright(A D T)\)_k thin\(upright(E F)_v\)_k $
