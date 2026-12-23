# Koshika · India's Dry Laboratory

![license](https://img.shields.io/badge/license-MIT-green?style=flat-square) ![stack](https://img.shields.io/badge/stack-HTML_·_JS_·_Vercel_·_Supabase-4338ca?style=flat-square) ![benches](https://img.shields.io/badge/benches-19-0f766e?style=flat-square) [![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25075353.svg)](https://doi.org/10.5281/zenodo.25075353) [![bio.tools](https://img.shields.io/badge/bio.tools-koshika-0d9488?style=flat-square)](https://bio.tools/koshika)

**कोशिका (koshika) = "cell".** A free, phone-friendly dry laboratory for Indian students, teachers and small labs, connected live to the world's public biology databases.

**Live: [koshika-dun.vercel.app](https://koshika-dun.vercel.app)** · no account needed · works offline once saved

## Benches

Most of these work out the answer on your own device, which means they work with no signal at all. The ones that ask another organisation for data need a connection, and say so.

| Bench | What it does | Data source |
|---|---|---|
| 🧪 Sequence Workbench | FASTA/GenBank import, GC/AT, base counts, mass, GC plot, reverse complement, 3-frame translation, ORF finder, 20 restriction enzymes, export FASTA/GenBank/JSON/CSV | your device |
| 🧬 Primer Studio | Primer3-method design, universal primers, primer check, Primer-BLAST specificity, any product size | your device + NCBI |
| 🎯 BLAST | blastn / blastp / blastx / tblastn, organism filter, identity, coverage, alignments, CSV | NCBI BLAST URL API |
| 🦠 Microbe ID | 16S rRNA identification against type strains, with the published identity thresholds and an honest account of what 16S cannot settle | NCBI 16S type strains |
| 🧫 Gel Simulator | Predicts band positions for PCR products and restriction digests, any ladder and agarose % | your device |
| ⭕ Plasmid Studio | Plasmid map from your own sequence, single-cutter finder, cloning plan checked against the vector | your device |
| 📈 Stats & Graphs | Mean, SD, 95% CI, Welch and paired t-tests, one-way ANOVA with Bonferroni, chart export | your device |
| 🌳 Alignment & Tree | Progressive multiple alignment, identity matrix, neighbour-joining tree with Jukes–Cantor correction | your device |
| 🧷 Protein Properties | Molecular weight, pI, extinction coefficient, A280, aliphatic index, GRAVY, hydropathy plot | your device + UniProt |
| 🔬 Assay Analysis | qPCR 2^−ΔΔCt with spread, amplification efficiency from a standard curve, growth rate from OD | your device |
| ⚗️ Buffers & Media | Weigh-outs from molarity, Henderson–Hasselbalch buffer pairs, standard recipes, antibiotic stocks | your device |
| 🧮 Lab Calculators | Nine everyday sums: molarity, dilution, primer resuspension, ligation ratio, Ta, master mix and more | your device |
| ✂️ CRISPR Designer | Guide RNAs for SpCas9, SaCas9 or Cas12a, scored only on rules you can check, with every point explained | your device |
| 📉 Sanger Viewer | Opens the `.ab1` a sequencing service emails back: chromatogram, quality scores, end trimming, clean sequence | your device |
| 🧊 3D Structures | Any PDB ID or your own `.pdb`, cartoon/stick/sphere/surface, spin | RCSB PDB + 3Dmol.js |
| 🧭 Gene Explorer | Genes in 19 species — model organisms plus wheat, maize, sorghum, foxtail millet, mung bean, pigeonpea, tomato and banana — by name or by identifier; location, transcripts, sequences, then the UniProt protein and its Reactome pathways | Ensembl, UniProt, Reactome |
| 🔎 NCBI Search | Nucleotide, Protein, Gene, PubMed; open results in the Workbench or Primer Studio | NCBI E-utilities |
| 🧬 Bacillus Wiki | Live gene pages for *B. subtilis* 168: function, regulation, sequence, papers | SubtiWiki (Göttingen) |
| 📚 Literature | 40M+ papers, open-access filter, abstracts, full text where it exists | Europe PMC, PubMed fallback |

Plus **Practicals**: eleven ready-made dry-lab exercises, each on one of these benches, with the steps, the result a class should reach, and a question to discuss. Free to print, adapt or translate. Every expected figure in them was produced by running the exercise on the site rather than estimated.

**Account & Saved** (optional, Supabase): email sign-in to keep sequences, primers and results across devices. Without accounts switched on, saved items stay on the user's device.

## Design notes

- **No build step.** Plain HTML, CSS and JavaScript, one file per bench, loaded when that bench is opened.
- **Nothing is uploaded.** Sequences you paste are analysed in your browser. Only the benches that query a public database send anything, and then only the query.
- **Works offline.** Help → *Save the whole site* keeps all 19 benches on the device (about 1 MB).
- **Every method is named.** The About page lists the published method behind each calculation, so a figure in a report can be defended.
- **Honest about limits.** Where a method cannot answer the question — 16S that cannot separate two species, a CRISPR guide that has not been checked against a genome — the page says so rather than printing a confident number.

## Run it

No build step. Any static server works for the browser parts:

```bash
python3 -m http.server 8000   # then open http://localhost:8000
```

BLAST, Microbe ID and Primer-BLAST need the `/api` functions, so use Vercel for the full site.

## Deploy on Vercel (free)

1. vercel.com → **Add New → Project** → import `koshika`.
2. Framework preset: **Other**. No build command. **Deploy**.

## Turn on accounts (Supabase, free)

1. supabase.com → **New project** (any name, region **Mumbai**).
2. **SQL Editor → New query** → paste `supabase/schema.sql` → **Run**.
3. **Project Settings → API** → copy the **Project URL** and the **anon public** key into `js/config.js`.
4. **Authentication → URL Configuration** → set **Site URL** to your Vercel address.

The anon key is designed to be public. Row Level Security in `schema.sql` lets each user read and change only their own saved items.

## Project layout

```
index.html        app shell and all bench views
primer.html       Primer Studio (embedded)
css/app.css       design system
js/core.js        router, network, storage, saved items, offline save
js/seq.js         sequence toolkit
js/icons.js       the drawn icon set
js/lang.js        English, Tamil, Hindi interface
js/*.js           one file per bench
js/primer/        primer design engine
js/teach.js       the eleven practicals
api/proxy.js      allow-listed proxy for NCBI, Europe PMC, RCSB, Ensembl, UniProt, Reactome, SubtiWiki
api/ncbi.js       proxy used by Primer Studio
sw.js             service worker: offline copy
tools/bump.sh     sets the cache tag in the three files that must agree
supabase/         database schema
vendor/           3Dmol.js and supabase-js (bundled copies)
```

## Changing it

One thing is easy to get wrong. The cache tag lives in three places — `index.html`, `KOSHIKA_V` in `js/config.js`, and the cache name in `sw.js` — and they must agree, or returning visitors are served an old copy of a bench. Use `tools/bump.sh <tag>` rather than editing them by hand; it sets all three and fails if any did not change.

```bash
tools/bump.sh 20261211c
```

## Roadmap

- A permanent DOI, so a figure made here can be cited properly
- Chickpea, pearl millet and finger millet, once Ensembl Plants carries them (checked: it does not yet)
- Practicals in Tamil
- Lab-tested primer database from Indian labs
- Thesis library for Indian colleges
- Partnership with IBDC for Indian data

## Citing

> Renaldi, P. (2026). *Koshika: a free browser-based dry laboratory for biology teaching and small labs* (Version 1.0) [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.25075353

`10.5281/zenodo.25075353` always resolves to the newest version; v1.0 is `10.5281/zenodo.25075354`. Koshika is also listed in the ELIXIR bio.tools registry as [`biotools:koshika`](https://bio.tools/koshika). Koshika's About page carries a version number and a build date, so a result can be traced to the build that produced it. If you use it in teaching or in a report, please cite the original data sources (NCBI, Europe PMC, RCSB PDB, Ensembl, UniProt, Reactome, SubtiWiki) and the published methods listed under **References** on that page, alongside Koshika itself.

## Credits

Built by **Paul Renaldi**, B.Sc. Biotechnology, Arignar Anna College (Arts & Science), Krishnagiri.
With thanks to **Killivalavan Sir** for the review that set the standard for citing methods.

**License:** MIT, see [LICENSE](LICENSE). Bundled libraries keep their own licences (see `vendor/README.md`).
