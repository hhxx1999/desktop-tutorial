# Electrochemistry Red Flags & Authoritative Benchmarks

> Reference basis: CODATA 2018 constants ($F = 96485.33212\ \text{C mol}^{-1}$, $R = 8.314462618\ \text{J mol}^{-1}\text{ K}^{-1}$); A. J. Bard & L. R. Faulkner, *Electrochemical Methods*; S. Nitopi et al., *Chem. Rev.* 2019, 119, 7610-7672 (CO2RR thermodynamics); IUPAC electrochemical definitions.

## 1. Reference Electrode Conversion (to RHE)

$$E_{\text{RHE}} = E_{\text{measured}} + E^\circ_{\text{ref}}(T) + \frac{\ln(10)\,R\,T}{F}\cdot \text{pH}$$

At $T = 298.15\ \text{K}$, $\frac{\ln(10) R T}{F} \approx 0.05916\ \text{V}$.

Standard reference potentials at 298.15 K (vs. SHE):
- `SHE` / `NHE`: `0.000 V`
- `Ag/AgCl (sat. KCl)`: `0.197 V`
- `Ag/AgCl (3.5M KCl)`: `0.205 V`
- `Ag/AgCl (3M KCl)`: `0.210 V`
- `SCE (sat. KCl)`: `0.241 V`
- `Hg/HgO (1M KOH)`: `0.098 V`
- `Hg/Hg2SO4 (sat. K2SO4)`: `0.640 V`

**Common Reviewer Red Flags**:
- Using `0.059 V` at elevated temperature (e.g., 60–80 °C PEM cells) without temperature correction.
- Using `Ag/AgCl` in strong alkaline media (e.g., 1 M KOH) without a salt bridge / double junction (risk of liquid junction drift and $\text{Ag}^+$ contamination).
- Omitting pH when claiming a potential vs. RHE.

## 2. iR Compensation Rules

- **Cathodic reactions** (HER, $\text{CO}_2$RR): ohmic drop makes measured potential more negative; compensated potential shifts **positively**:
  $$E_{\text{corr}} = E_{\text{uncorr}} + |I| \cdot R_s \cdot f_{\text{comp}}$$
- **Anodic reactions** (OER): ohmic drop makes measured potential more positive; compensated potential shifts **negatively**:
  $$E_{\text{corr}} = E_{\text{uncorr}} - |I| \cdot R_s \cdot f_{\text{comp}}$$
- **Hard Blocker**: $f_{\text{comp}} > 1.0$ (over-compensation) or $R_s < 0$.
- **Reviewer Warning**: $f_{\text{comp}} = 1.0$ (100% iR compensation) without reporting uncompensated curves, or high current density ($|j| > 50\ \text{mA cm}^{-2}$) without reporting $R_s$ and compensation percentage.

## 3. Standard Equilibrium Potentials (298.15 K, vs. RHE)

| Reaction / Product | $n$ ($e^-$) | $E^\circ_{\text{RHE}}$ (V) | Full-Cell $E^\circ_{\text{cell}}$ vs. OER (V) |
|---|---:|---:|---:|
| HER ($\text{H}_2$) | 2 | 0.000 | 1.229 (thermoneutral: 1.481) |
| OER ($\text{O}_2$) | 4 | 1.229 | — |
| $\text{CO}_2 \to \text{CO}$ | 2 | -0.106 | 1.335 |
| $\text{CO}_2 \to \text{HCOOH}$ (aq) | 2 | -0.199 | 1.428 |
| $\text{CO}_2 \to \text{CH}_4$ | 8 | +0.169 | 1.060 |
| $\text{CO}_2 \to \text{C}_2\text{H}_4$ | 12 | +0.064 | 1.165 |
| $\text{CO}_2 \to \text{C}_2\text{H}_5\text{OH}$ | 12 | +0.084 | 1.145 |
| $\text{CO}_2 \to \text{n-C}_3\text{H}_7\text{OH}$ | 18 | +0.095 | 1.134 |

## 4. Faradaic Efficiency (FE) & Energy Efficiency (EE) Closures

- **Charge closure**: $\sum_i \text{FE}_i$ (including parasitic HER in $\text{CO}_2$RR) physically must be $\le 100\%$. Allow $\pm 5\%$ experimental GC/NMR tolerance (`> 105%` is a **BLOCKER**; `< 85%` triggers a **WARNING** for unmeasured liquid/gas products, carbonate crossover, or catalyst reduction).
- **Full-cell Energy Efficiency**:
  $$\text{EE}_i = \frac{E^\circ_{\text{cell}, i}}{V_{\text{cell}}} \times \text{FE}_i$$
  Under isothermal ambient conditions without external heat input, $V_{\text{cell}} < E^\circ_{\text{rev}}$ while sustaining net synthesis current, or $\sum \text{EE}_i > 100\%$, is a **thermodynamic BLOCKER**.

## 5. Normalization & Catalyst Integrity Checks

- Always distinguish **geometric current density** ($j_{\text{geo}}$) from **ECSA-normalized current density** ($j_{\text{ECSA}}$) and **mass activity**. Claiming record intrinsic activity using only $j_{\text{geo}}$ on high-loading 3D foam/GDE electrodes triggers a **WARNING**.
- Using Pt counter electrodes in HER/$\text{CO}_2$RR without a membrane separator risks Pt dissolution and redeposition onto the working electrode (**WARNING**).
