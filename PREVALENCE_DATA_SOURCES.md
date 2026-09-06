# Data sources for real disease prevalence (option C)

Research notes for replacing the local detection counts with genuine regional
prevalence data. Compiled 2026-09-06.

**Headline finding:** there is no free, real-time, per-region API that returns
"X% of rice fields in region Y have leaf blast." That data does not exist as a
queryable service anywhere. What *does* exist splits into three usable layers
that can be combined — a curated loss/incidence baseline from the literature, a
live presence/absence filter, and production weighting. Everything below is
sorted by how usable it actually is.

---

## What "prevalence" has to mean before any of this is useful

Pick the definition first; it determines which sources apply.

| Definition | Means | Available? |
| --- | --- | --- |
| **Incidence** | share of fields/plants affected in a region | Only from field surveys — patchy, national, rarely public |
| **Yield loss** | % of potential yield lost to that pathogen | ✅ Best-documented; expert-elicited estimates exist per pathogen per region |
| **Presence** | is the pathogen recorded in this country at all | ✅ Free API, country-level, no rates |
| **Diagnosis share** | share of clinic diagnoses attributable to it | Exists (plant clinics) but access-controlled |

The realistic target is **yield loss by pathogen × region**, filtered by
**presence in the user's country**, optionally weighted by **production**.

---

## Tier 1 — usable now, free, programmatic

### EPPO Global Database API — pathogen presence by country

The one genuinely free, well-documented, queryable source relevant to this app.
Run by the European and Mediterranean Plant Protection Organization; despite the
name, coverage is global.

- **Docs:** <https://data.eppo.int/apis/GDAPI> · OpenAPI spec at
  `https://api.eppo.int/gd/v2/eppo_api_gd_v2.yml`
- **Auth:** API key in an `X-Api-Key` header; registration on EPPO Data Services
  and acceptance of their Open Data Licence terms.
- **Rate limit:** 2000 requests per IP per 10-second window (HTTP 429 beyond).
- **Endpoint that matters:** `GET /taxons/taxon/{EPPOCODE}/distribution` —
  returns per-country records with `country_iso`, `peststatus`, `yr_situation`,
  `yr_introd`, `yr_erad`.
- **Also useful:** `GET /country/{ISOCODE}/presence` (everything recorded in one
  country — one call gets the whole filter for a user's location),
  `GET /references/distributionStatus` (decodes `peststatus`).

**What it gives PhytoScan:** an honest, live "this disease is/isn't recorded in
your country, status as of {year}" badge, and a way to suppress diseases that
have never been reported where the user is. **What it does not give:** any rate,
incidence, or severity. Presence is not prevalence — do not render it as one.

Each of the nine pathogens needs its EPPO code looked up once (e.g. via
`GET /taxons/...` search) and stored alongside the rows in `data/disease_db.json`.

### FAOSTAT API — rice production and area by country

- **Repo/docs:** <https://github.com/FAOSTAT/faostat-api> · Python client:
  <https://pypi.org/project/faostat/>
- **Auth:** none. JSON or CSV. Filter by area, item, element, year.
- **Relevant:** domain QCL (Crops and Livestock Products), item code **27**
  ("Rice, paddy"), elements "Area harvested" / "Production" / "Yield".

Not disease data. Its role is weighting and context — turning a per-hectare loss
estimate into a meaningful figure for the user's country, and replacing the
currently hardcoded `food_security` seed numbers in `data/disease_db.json` with
sourced, dated values.

---

## Tier 2 — authoritative, but manual extraction

### Savary et al. (2019), *The global burden of pathogens and pests on major food crops*

The reference work for this problem. Expert-elicited yield-loss estimates per
pathogen, per crop, across defined production hotspots.

- *Nature Ecology & Evolution* 3, 430–439 · <https://doi.org/10.1038/s41559-018-0793-y>
  · PubMed [30718852](https://pubmed.ncbi.nlm.nih.gov/30718852/)
- **Rice global loss: 30.0% (range 24.6–40.9%)** — which is where the "30%"
  already sitting in `data/disease_db.json` ultimately traces to.
- The per-pathogen, per-region breakdown lives in the **supplementary tables**,
  not the article body.

**Catch:** paywalled, and there is no API. This is a one-time manual extraction
into a seed table, with the citation and vintage recorded per row.

> ⚠️ Much of the literature points to `globalcrophealth.org` as the companion
> database for this work. **That domain has lapsed** — as of 2026-09-06 it
> 301-redirects to an unrelated commercial site. Do not link users to it, and
> treat any secondary source that still cites it as stale.

### CABI Global Burden of Crop Loss (GBCL)

Successor initiative, explicitly modelled on the Global Burden of Disease
programme, with **rice as one of three focus cereals** (with maize and wheat).
Building exactly the dataset option (c) wants, from published field trials plus
text-mined grey literature.

- <https://www.cabi.org/projects/global-burden-of-crop-loss/>
- <https://www.cabi.org/global-burden-crop-loss/how-we-work/>

No public API found. Worth monitoring, and worth contacting directly — a
research-use enquiry is plausible for a project like this.

### CABI PlantwisePlus Knowledge Bank

The closest thing anywhere to true diagnosis-share data: networks of plant
clinics across ~33 countries in Africa, Asia and Latin America, where plant
doctors record farmer-presented diagnoses into a central system.

- <https://plantwiseplusknowledgebank.org/>

**Catch:** the factsheet library is open access, but **clinic diagnosis records
are access-controlled** — viewable only by users identified by the contributing
national partners. Not obtainable without a partnership agreement.

### IRRI — PRIME and the dataset catalog

- **PRIME** (Pest Risk Identification and Management), with the Philippine
  Bureau of Plant Industry, PhilRice and the Department of Agriculture, monitors
  roughly **2,800 rice fields** across the Philippines for pest and disease
  incidence, feeding periodic bulletins.
- **DESK@SIRS**, IRRI's searchable catalog of rice research datasets, is the
  route to any underlying survey data:
  <https://sti-portal.fao.org/innovations/searchable-catalog-international-rice-research-institute-irri-rice-research-datasets>

Real field incidence, but bulletin-shaped rather than API-shaped, and Philippines
-scoped. Highest-value source if PhytoScan is deployed in the Philippines.

### National plant protection organisations

For any single deployment country this usually beats every global source:
PhilRice (PH), BRRI (BD), ICAR-NCIPM (IN), Plant Protection Department (VN).
Formats vary from open portals to PDF bulletins.

---

## Tier 3 — checked, not recommended

| Source | Why not |
| --- | --- |
| `globalcrophealth.org` | Domain lapsed; redirects to an unrelated commercial site |
| Kaggle / HuggingFace rice datasets | Image classification corpora — no geography, no prevalence |
| GBIF occurrence records | Specimen observations, heavily collection-biased; not field incidence |
| Pathogen population-genetics papers | Isolate counts from sampling campaigns, not field prevalence |

---

## Recommended shape for option (c)

Three layers, only one of which is live:

```
prevalence(disease, country)
  = baseline_yield_loss[disease][region]      # curated, Savary et al. + literature
  × presence_filter(disease, country)         # live, EPPO API, cached
  ( × production_weight(country)              # optional, FAOSTAT, cached )
```

Concretely:

1. **New table `disease_prevalence`** — `(crop, disease_id, region, metric,
   value, value_low, value_high, source, source_url, as_of_year)`. Seeded from a
   curated JSON, same pattern as the existing `diseases` seed. `metric` matters:
   never mix yield-loss and incidence in one column.
2. **Add `eppo_code` to `data/disease_db.json`** so the presence lookup has a key.
3. **A refresh script** (`scripts/refresh_prevalence.py`), run manually or on a
   schedule, that hits EPPO and FAOSTAT and writes results to a cache table —
   never called from the request path, so `/analyze` stays fast and works offline.
4. **Region resolution** — needs the user's country. The opt-in coordinates
   already added for the Map view can supply it via reverse geocoding, with a
   manual country selector as the fallback. Absent that, show global figures and
   label them global.
5. **Provenance in the UI** — every figure carries its source and year. This
   chart's whole failure mode has been implying precision it doesn't have.

**Do not** ship (c) as an unattributed number. A curated, cited, dated table
refreshed twice a year is more honest and more useful than a live-looking figure
with no provenance.

---

## Open questions before building

- **Which metric ships?** Yield loss is best documented; incidence is what
  "prevalence" implies to a farmer. They are not interchangeable.
- **Which regions?** Savary's hotspot regions do not map cleanly onto countries.
- **Is EPPO's licence compatible** with redisplaying presence data in the app?
  Their Open Data Licence terms need reading before shipping, not after.
- **Is the deployment single-country?** If it is the Philippines, PRIME plus
  PhilRice beats the entire global-source stack above.
