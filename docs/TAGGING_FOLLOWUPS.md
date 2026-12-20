# Tagging Follow-Ups & Potential Duplicate Stubs

Internal tracking notes for potential spelling variants or duplicate `_people/*.md` stubs noticed during tagging reviews that require human verification before consolidating.

> [!NOTE]
> `docs/` is excluded from the Jekyll `_site/` build in `_config.yml`. Per [`AGENTS.md`](../AGENTS.md), these entries strictly record observed frontmatter/title discrepancies in the repository without altering published content until verified by a human contributor.

---

## Potential `_people` Spelling Variants to Verify

### 1. `annabelle_haled` vs. `annabelle_hale`
- **Variant A (`annabelle_haled` — `Annabelle HaleD`)**:
  - Stub: `_people/annabelle_haled.md` (PR #411)
  - Clip: `_clips/camp_hollywood_2016_nial_bruce_and_annabelle.md`
    - `title`: `"Nial Bruce and Annabelle HaleD"`
    - `event`: `camp_hollywood_2016`
    - `people`: `[nial_bruce, annabelle_haled]`
- **Variant B (`annabelle_hale` — `Annabelle Hale`)**:
  - Stub: `_people/annabelle_hale.md` (PR #411)
  - Clip: `_clips/camp_hollywood_2017_amateur_5.md`
    - `title`: `"Camp Hollywood 2017 - Amateur Showcase - Nial Bruce & Annabelle Hale"`
    - `event`: `camp_hollywood_2017`
    - `people`: `[nial_bruce, annabelle_hale]`

### 2. `sara_breck` vs. `sarah_breck`
- **Variant A (`sara_breck` — `Sara Breck`)**:
  - Stub: `_people/sara_breck.md` (PR #410 / `eea6395`)
  - Clip: `_clips/camp_hollywood_2016_dax_hock_and_sara_breck.md`
    - `title`: `"Dax Hock and Sara Breck"`
    - `event`: `camp_hollywood_2016`
    - `people`: `[dax_hock, sara_breck]`
- **Variant B (`sarah_breck` — `Sarah Breck`)**:
  - Stub: `_people/sarah_breck.md` (PR #411)
  - Clip: `_clips/camp_hollywood_2017_open_dax.md`
    - `title`: `"Camp Hollywood 2017 - Open Showcase - Dax Hock & Sarah Breck"`
    - `event`: `camp_hollywood_2017`
    - `people`: `[dax_hock, sarah_breck]`

### 3. `james_bianco` vs. `j_j_bianco`
- **Variant A (`james_bianco` — `James Bianco`)**:
  - Stub: `_people/james_bianco.md` (PR #411 / `928cb73`)
  - Clip: `_clips/camp_hollywood_2016_james_bianco_and_irina.md`
    - `title`: `"James Bianco and Irina Amzashvili"`
    - `event`: `camp_hollywood_2016`
    - `people`: `[james_bianco, irina_amzashvili]`
- **Variant B (`j_j_bianco` — `J.J. Bianco`)**:
  - Stub: `_people/j_j_bianco.md` (PR #412)
  - Clip: `_clips/camp_hollywood_2018_open_j_j.md`
    - `title`: `"Camp Hollywood 2018 - Open Showcase - Natalia Eristavi & J.J.  Bianco"`
    - `event`: `camp_hollywood_2018`
    - `people`: `[natalia_eristavi, j_j_bianco]`

### 4. `eun_gyeong_park` vs. `eungyeong_park`
- **Variant A (`eun_gyeong_park` — `Eun Gyeong Park`)**:
  - Stub: `_people/eun_gyeong_park.md` (PR #413)
  - Clip: `_clips/ilhc_2022_3rd_place_eun_gyeong_park_yejun_choi.md` (`"3rd Place: Eun Gyeong Park & Yejun Choi - Video Showcase - ILHC 2022"`, `ilhc_2022`)
- **Variant B (`eungyeong_park` — `Eungyeong Park`)**:
  - Stub: `_people/eungyeong_park.md` (PR #412 & PR #413)
  - Clips:
    - `_clips/camp_hollywood_2023_camp_hollywood_xxv_amateur_3.md` (`"Camp Hollywood XXV - Amateur Showcase - Yejun Choi & Eungyeong Park"`, `camp_hollywood_2023`)
    - `_clips/ilhc_2021_eungyeong_park_yejun_choi_video_ilhc.md` (`"EunGyeong Park & Yejun Choi - Video Showcase - ILHC 2021"`, `ilhc_2021`)

### 5. `jing_yi_chiew` vs. `jingyi_chiew`
- **Variant A (`jing_yi_chiew` — `Jing Yi Chiew`)**:
  - Stub: `_people/jing_yi_chiew.md` (PR #413)
  - Clips:
    - `_clips/ilhc_2018_open_lindy_hop_draw_finals_7.md` (`"ILHC 2018 - Open Lindy Hop Draw Finals - Bryan Soto & Jing Yi Chiew"`, `ilhc_2018`)
    - `_clips/ilhc_2018_open_showcase_finals_willie.md` (`"ILHC 2018 - Open Showcase Finals - Willie Lin & Jing Yi Chiew (Taiwan)"`, `ilhc_2018`)
- **Variant B (`jingyi_chiew` — `Jingyi Chiew`)**:
  - Stub: `_people/jingyi_chiew.md` (PR #413)
  - Clip: `_clips/ilhc_2022_1st_place_jingyi_chiew_willie_lin_open.md` (`"1st Place: Jingyi Chiew & Willie Lin - Open Classic Finals - ILHC 2022"`, `ilhc_2022`)

### 6. `ye_jun_choi` vs. `yejun_choi`
- **Variant A (`ye_jun_choi` — `Ye Jun Choi`)**:
  - Stub: `_people/ye_jun_choi.md` (PR #413)
  - Clips:
    - `_clips/ilhc_2021_youngkyeong_jeong_ye_jun_choi_advanced.md` (`"Youngkyeong Jeong & Ye Jun Choi - Advanced Classic Lindy Hop - ILHC 2021"`, `ilhc_2021`)
    - `_clips/ilhc_2022_youngkyeong_jeong_ye_jun_choi_advanced.md` (`"Youngkyeong Jeong & Ye Jun Choi - Advanced Classic Lindy Hop - ILHC 2022"`, `ilhc_2022`)
- **Variant B (`yejun_choi` — `Yejun Choi`)**:
  - Stub: `_people/yejun_choi.md` (PR #412 & PR #413)
  - Clips:
    - `_clips/camp_hollywood_2023_camp_hollywood_xxv_amateur_3.md` (`"Camp Hollywood XXV - Amateur Showcase - Yejun Choi & Eungyeong Park"`, `camp_hollywood_2023`)
    - `_clips/ilhc_2021_eungyeong_park_yejun_choi_video_ilhc.md` (`"EunGyeong Park & Yejun Choi - Video Showcase - ILHC 2021"`, `ilhc_2021`)
    - `_clips/ilhc_2022_3rd_place_eun_gyeong_park_yejun_choi.md` (`"3rd Place: Eun Gyeong Park & Yejun Choi - Video Showcase - ILHC 2022"`, `ilhc_2022`)

### 7. `aniya_correa` vs. `aniyah_correa`
- **Variant A (`aniya_correa` — `Aniya Correa`)**:
  - Stub: `_people/aniya_correa.md` (PR #413)
  - Clip: `_clips/ilhc_2018_juniors_jermaine_trevon.md` (`"ILHC 2018 - Juniors - Jermaine Trevon Donald & Aniya Correa"`, `ilhc_2018`)
- **Variant B (`aniyah_correa` — `Aniyah Correa`)**:
  - Stub: `_people/aniyah_correa.md` (PR #413)
  - Clip: `_clips/ilhc_2017_juniors_jonathan_stewart.md` (`"ILHC 2017   Juniors   Jonathan Stewart & Aniyah Correa"`, `ilhc_2017`)

### 8. `albert_ferran` vs. `albert_ferran_toll`
- **Variant A (`albert_ferran` — `Albert Ferran`)**:
  - Stub: `_people/albert_ferran.md` (PR #413)
  - Clip: `_clips/ilhc_2018_open_balboa_draw_finals.md` (`"ILHC 2018 - Open Balboa Draw Finals - Albert Ferran & Annabel Quisao"`, `ilhc_2018`)
- **Variant B (`albert_ferran_toll` — `Albert Ferran Toll`)**:
  - Stub: `_people/albert_ferran_toll.md` (PR #413)
  - Clip: `_clips/ilhc_2018_open_strictly_balboa_finals_3.md` (`"ILHC 2018 - Open Strictly Balboa Finals - Albert Ferran Toll & Neus Castells (Catalonia)"`, `ilhc_2018`)

### 9. `laia_puig` vs. `laia_puig_azagra`
- **Variant A (`laia_puig` — `Laia Puig`)**:
  - Stub: `_people/laia_puig.md` (PR #413)
  - Clips:
    - `_clips/ilhc_2017_open_classic_finals_gustav.md` (`"ILHC 2017 - Open Classic Finals - Gustav Jakobsson & Laia Puig"`, `ilhc_2017`)
    - `_clips/ilhc_2017_pro_showcase_gustav_laia.md` (`"ILHC 2017   Pro Showcase   Gustav Jakobsson & Laia Puig"`, `ilhc_2017`)
    - `_clips/ilhc_2018_all_star_draw_lindy_hop_nils.md` (`"ILHC 2018 - All-Star Draw Lindy Hop Finals - Nils Andrén & Laia Puig"`, `ilhc_2018`)
    - `_clips/ilhc_2018_open_classic_finals_gustav.md` (`"ILHC 2018 - Open Classic Finals - Gustav Jakobsson & Laia Puig (Sweden & Spain)"`, `ilhc_2018`)
- **Variant B (`laia_puig_azagra` — `Laia Puig Azagra`)**:
  - Stub: `_people/laia_puig_azagra.md` (PR #413)
  - Clips:
    - `_clips/ilhc_2020_all_star_classic_lindy_hop.md` (`"ILHC 2020 - All-Star Classic Lindy Hop - Laia Puig Azagra & Gustav Jakobsson (Barcelona)"`, `ilhc_2020`)
    - `_clips/ilhc_2021_laia_puig_azagra_all_star_solo_jazz.md` (`"Laia Puig Azagra - All-Star Solo Jazz & Charleston Finals - ILHC 2021"`, `ilhc_2021`)

### 10. `gabi_gross` vs. `gabby_gross`
- **Variant A (`gabi_gross` — `Gabi Gross`)**:
  - Stub: `_people/gabi_gross.md` (PR #413)
  - Clip: `_clips/ilhc_2018_juniors_mario_mitchell_jr.md` (`"ILHC 2018 - Juniors - Mario Mitchell Jr & Gabi Gross"`, `ilhc_2018`)
- **Variant B (`gabby_gross` — `Gabby Gross`)**:
  - Stub: `_people/gabby_gross.md` (PR #411 / `928cb73`)
  - Clips:
    - `_clips/camp_hollywood_2017_amateur_8.md` (`"Camp Hollywood 2017 - Amateur Showcase - Mario Mitchell & Gabby Gross"`, `camp_hollywood_2017`)
    - `_clips/ilhc_2017_juniors_mario_mitchell_jr.md` (`"ILHC 2017 - Juniors - Mario Mitchell, Jr  & Gabby Gross"`, `ilhc_2017`)

### 11. `yuyu_yeonjeong_you` vs. `yeonjeong_you`
- **Variant A (`yuyu_yeonjeong_you` — `Yuyu Yeonjeong You`)**:
  - Stub: `_people/yuyu_yeonjeong_you.md` (PR #413)
  - Clips:
    - `_clips/ilhc_2020_advanced_classic_lindy_hop_12.md` (`"ILHC 2020 - Advanced Classic Lindy Hop - Yuyu Yeonjeong You & Daewoong Kim (South Korea)"`, `ilhc_2020`)
    - `_clips/ilhc_2021_2nd_place_yuyu_yeonjeong_you_joy_intae.md` (`"2nd Place: Yuyu Yeonjeong You & Joy Intae Yeo - Advanced Classic Lindy Hop - ILHC 2021"`, `ilhc_2021`)
    - `_clips/ilhc_2021_yuyu_yeonjeong_you_all_star_solo_jazz.md` (`"Yuyu Yeonjeong You - All-Star Solo Jazz & Charleston Finals - ILHC 2021"`, `ilhc_2021`)
    - `_clips/ilhc_2022_1st_place_yuyu_yeonjeong_you_all_star.md` (`"1st Place: Yuyu Yeonjeong You - All-Star Solo Jazz Finals - ILHC 2022"`, `ilhc_2022`)
- **Variant B (`yeonjeong_you` — `Yeonjeong You`)**:
  - Stub: `_people/yeonjeong_you.md` (PR #411 / `928cb73`)
  - Clip: `_clips/camp_hollywood_2017_amateur.md` (`"Camp Hollywood 2017 - Amateur Showcase - Beomsup Kim & Yeonjeong You"`, `camp_hollywood_2017`)

### 12. `mario_mitchell_jr` vs. `mario_mitchell`
- **Variant A (`mario_mitchell_jr` — `Mario Mitchell Jr`)**:
  - Stub: `_people/mario_mitchell_jr.md` (PR #413)
  - Clips:
    - `_clips/ilhc_2017_juniors_mario_mitchell_jr.md` (`"ILHC 2017 - Juniors - Mario Mitchell, Jr  & Gabby Gross"`, `ilhc_2017`)
    - `_clips/ilhc_2018_juniors_mario_mitchell_jr.md` (`"ILHC 2018 - Juniors - Mario Mitchell Jr & Gabi Gross"`, `ilhc_2018`)
- **Variant B (`mario_mitchell` — `Mario Mitchell`)**:
  - Stub: `_people/mario_mitchell.md` (PR #411 / `928cb73`)
  - Clip: `_clips/camp_hollywood_2017_amateur_8.md` (`"Camp Hollywood 2017 - Amateur Showcase - Mario Mitchell & Gabby Gross"`, `camp_hollywood_2017`)

### 13. `michael_grosser` vs. `mike_grosser`
- **Variant A (`michael_grosser` — `Michael Grosser`)**:
  - Stub: `_people/michael_grosser.md` (PR #413)
  - Clip: `_clips/ilhc_2018_open_showcase_finals_michael.md` (`"ILHC 2018 - Open Showcase Finals - Michael Grosser & Heather Ballew (USA)"`, `ilhc_2018`)
- **Variant B (`mike_grosser` — `Mike Grosser`)**:
  - Stub: `_people/mike_grosser.md` (PR #411 / `928cb73` & PR #413)
  - Clips:
    - `_clips/camp_hollywood_2017_amateur_6.md` (`"Camp Hollywood 2017 - Amateur Showcase - Mike Grosser & Ruth Evelyn"`, `camp_hollywood_2017`)
    - `_clips/ilhc_2018_advanced_lindy_hop_draw_mike.md` (`"ILHC 2018 - Advanced Lindy Hop Draw Finals - Mike Grosser & Dee Locke"`, `ilhc_2018`)

### 14. `jermaine_trevon_donald` vs. `jermaine_donald`
- **Variant A (`jermaine_trevon_donald` — `Jermaine Trevon Donald`)**:
  - Stub: `_people/jermaine_trevon_donald.md` (PR #413)
  - Clip: `_clips/ilhc_2018_juniors_jermaine_trevon.md` (`"ILHC 2018 - Juniors - Jermaine Trevon Donald & Aniya Correa"`, `ilhc_2018`)
- **Variant B (`jermaine_donald` — `Jermaine Donald`)**:
  - Stub: `_people/jermaine_donald.md` (PR #411 / `928cb73` & PR #413)
  - Clips:
    - `_clips/camp_hollywood_2017_amateur_11.md` (`"Camp Hollywood 2017 - Amateur Showcase - Jermaine Donald & Mariana Mitchell"`, `camp_hollywood_2017`)
    - `_clips/ilhc_2017_juniors_jermaine_donald.md` (`"ILHC 2017   Juniors   Jermaine Donald & Mariana Mitchell"`, `ilhc_2017`)

---

## Consolidation Checklist (Once Canonical Spelling Is Confirmed)

When merging `<typo_slug>` into `<canonical_slug>`:
1. Update every `_clips/*.md` referencing `<typo_slug>` (top-level `people:` and any `segments[*].people`) to `<canonical_slug>`.
2. Remove `_people/<typo_slug>.md` and, if `<typo_slug>` was already published on `gh-pages`, add `redirect_from: ["/people/<typo_slug>/"]` to `_people/<canonical_slug>.md` (note: check `parse_submission.py` stub-frontmatter validation rules if `_people/<canonical_slug>.md` has an empty body, or add `aliases:` / `redirect_from:` per repository convention).
3. Update `scripts/tagging/data/people_aliases.yml` so the normalized typo string maps to `<canonical_slug>` (preventing future re-creation) and clean up `<typo_slug>` entries in `scripts/tagging/data/partnerships.yml`.
