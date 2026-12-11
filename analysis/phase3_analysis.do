*==============================================================================
* Digital Markets & Price Discrimination Analysis
* Group 2  -  Expedia.com  -  Milan, 25 Jan to 1 Feb 2027
* Subol, Yihdego
*
* Phase III: descriptive statistics, significance testing, OLS regression.
* Input : data/final/dataset_expedia.csv   (one row per hotel x country)
* Output: output/phase3_analysis.log + figures + tables
*==============================================================================

clear all
set more off
capture log close

*------------------------------------------------------------------------------
* 0. Paths
*------------------------------------------------------------------------------
* Support running from either the project root or its analysis/ directory.
global PROJ "."
capture confirm file "$PROJ/data/final/dataset_expedia.csv"
if _rc {
    global PROJ ".."
    capture confirm file "$PROJ/data/final/dataset_expedia.csv"
}
if _rc {
    di as error "Cannot find data/final/dataset_expedia.csv."
    di as error "Set Stata's working directory to the project root or analysis/."
    exit 601
}
capture confirm file "$PROJ/analysis/dataset_expedia.csv"
if _rc {
    di as error "Cannot find analysis/dataset_expedia.csv."
    di as error "Run python -m expedia_scraper.build_dataset first."
    exit 601
}

global DATA "$PROJ/data/final"
global OUT  "$PROJ/output"
capture mkdir "$OUT"

log using "$OUT/phase3_analysis.log", replace text

*------------------------------------------------------------------------------
* 1. Load and prepare
*------------------------------------------------------------------------------
import delimited "$PROJ/analysis/dataset_expedia.csv", clear varnames(1) encoding(UTF-8)

* Blank cells import as strings if the column is mixed. Force numeric.
foreach v in price stars rating n_reviews distance_center distance_station ///
             breakfast free_cancel hotel_id country_id richer_country {
    capture confirm numeric variable `v'
    if _rc {
        destring `v', replace force
    }
}

label define cty 1 "Italy" 2 "France" 3 "Germany" ///
                 4 "Hungary" 5 "Romania" 6 "Bulgaria"
label values country_id cty
label define rich 0 "Eastern" 1 "Western"
label values richer_country rich

label var price            "Total price for 7 nights (EUR)"
label var richer_country   "Request from a Western country"
label var stars            "Hotel category (stars)"
label var rating           "Average review score"
label var distance_center  "Distance from the Duomo (km)"

gen lnprice = ln(price)
label var lnprice "ln(total price)"

* Hotels observed in all six countries. The paired test and the within-hotel
* comparison need these; the unpaired test can use everything.
bysort hotel_id: egen n_price = count(price)
gen byte balanced = (n_price == 6)
label var balanced "Hotel priced in all 6 countries"

qui count
local n_rows = r(N)
qui count if !missing(price)
local n_priced = r(N)
qui count if balanced & country_id==1
local n_bal = r(N)
preserve
    qui keep hotel_id
    qui duplicates drop
    qui count
    local n_hotels = r(N)
restore

di as txt _n "{hline 60}"
di as txt "Rows                       : " %6.0f `n_rows'
di as txt "Distinct hotels            : " %6.0f `n_hotels'
di as txt "Rows with a price          : " %6.0f `n_priced'
di as txt "Hotels priced in all 6     : " %6.0f `n_bal'
di as txt "{hline 60}"

* Sanity: the brief requires exactly 6 rows per hotel.
if `n_rows' != `n_hotels'*6 {
    di as error "WARNING: rows != hotels x 6. Run validate.py before analysing."
}

*==============================================================================
* 2. DESCRIPTIVE STATISTICS
*==============================================================================
di as res _n "=== 2.1 Summary statistics ==="

summarize price stars rating n_reviews distance_center distance_station, detail

* By country, then by the West/East split
tabstat price, by(country_id) stat(n mean sd min p25 median p75 max) ///
        format(%9.2f) columns(statistics)
tabstat price, by(richer_country) stat(n mean sd median) format(%9.2f)

* Share of offers with breakfast / free cancellation, by group.
* These are the obvious alternative explanations for a price gap, so report
* them next to the prices rather than in a footnote.
tabstat breakfast free_cancel, by(richer_country) stat(mean n) format(%9.3f)

di as res _n "=== 2.2 Distribution of prices ==="

* Histogram of the price level, with a kernel density overlay.
histogram price, bin(30) percent ///
    kdensity kdenopts(lwidth(medthick)) ///
    title("Distribution of total prices, Expedia") ///
    subtitle("Milan, 7 nights, 2 adults, 6 request countries pooled") ///
    xtitle("Total price for the stay (EUR)") ytitle("Percent of observations") ///
    note("Source: own collection. One observation = one hotel seen from one country.") ///
    scheme(s1color)
graph export "$OUT/fig1_price_histogram.png", replace width(1600)

* The log transform is what the regression uses, so show it too.
histogram lnprice, bin(30) percent kdensity kdenopts(lwidth(medthick)) ///
    title("Distribution of log prices") xtitle("ln(total price)") ///
    scheme(s1color)
graph export "$OUT/fig2_lnprice_histogram.png", replace width(1600)

* Overlapping densities of log price, Western vs Eastern requests.
twoway (kdensity lnprice if richer_country==1, lwidth(medthick)) ///
       (kdensity lnprice if richer_country==0, lwidth(medthick) lpattern(dash)), ///
    legend(order(1 "Western (IT, FR, DE)" 2 "Eastern (HU, RO, BG)") rows(1)) ///
    title("Log price by country group") ///
    subtitle("Same hotels, same dates, same platform") ///
    xtitle("ln(total price)") ytitle("Density") ///
    note("A rightward shift of the solid curve = higher prices shown to Western requests.") ///
    scheme(s1color)
graph export "$OUT/fig3_lnprice_density_by_group.png", replace width(1600)

* Box plot by country makes an outlier or a bad conversion obvious.
graph box price, over(country_id, label(angle(45))) ///
    title("Total price by country of request") ytitle("EUR") scheme(s1color)
graph export "$OUT/fig4_price_box_by_country.png", replace width(1600)

*==============================================================================
* 3. SIGNIFICANCE TESTING
*==============================================================================

*------------------------------------------------------------------------------
* 3.1 Unpaired t-test: all Western prices against all Eastern prices
*------------------------------------------------------------------------------
di as res _n "=== 3.1 Unpaired t-test (Western vs Eastern) ==="

ttest price, by(richer_country)

scalar gap_unp  = r(mu_2) - r(mu_1)
scalar se_unp   = r(se)
scalar t_unp    = r(t)
scalar p_unp    = r(p)

*------------------------------------------------------------------------------
* 3.2 Paired t-test: per hotel, mean Western price minus mean Eastern price
*------------------------------------------------------------------------------
di as res _n "=== 3.2 Paired t-test (within hotel) ==="

preserve
    keep if balanced & !missing(price)
    collapse (mean) price, by(hotel_id richer_country)
    reshape wide price, i(hotel_id) j(richer_country)
    rename price1 price_west
    rename price0 price_east
    label var price_west "Mean price, 3 Western countries"
    label var price_east "Mean price, 3 Eastern countries"

    gen diff = price_west - price_east
    label var diff "Western minus Eastern, same hotel"

    summarize diff, detail
    ttest price_west == price_east

    scalar gap_pair = r(mu_1) - r(mu_2)
    scalar se_pair  = r(se)
    scalar t_pair   = r(t)
    scalar p_pair   = r(p)
    scalar n_pair   = r(N_1)

    * How many hotels are dearer from the West? A sign test is distribution-free
    * and a useful robustness check next to the t-test.
    count if diff > 0
    local npos = r(N)
    count if diff < 0
    local nneg = r(N)
    di as txt "Hotels dearer from Western IPs: `npos'   dearer from Eastern IPs: `nneg'"
    signrank price_west = price_east

    * Histogram of the within-hotel difference: the paired test in one picture.
    histogram diff, bin(30) percent kdensity ///
        xline(0, lpattern(dash) lcolor(gs8)) ///
        title("Within-hotel price difference, Western minus Eastern") ///
        xtitle("EUR") ///
        note("Mass to the right of zero = the same hotel costs more from a Western IP.") ///
        scheme(s1color)
    graph export "$OUT/fig5_paired_difference.png", replace width(1600)
restore

*------------------------------------------------------------------------------
* 3.3 Why the two tests differ
*------------------------------------------------------------------------------
di as res _n "=== 3.3 Unpaired vs paired: same gap, different precision ==="
di as txt "{hline 70}"
di as txt "                      gap (EUR)     s.e.         t          p"
di as txt "Unpaired          " %10.2f gap_unp  %10.2f se_unp  %9.2f t_unp  %9.4f p_unp
di as txt "Paired            " %10.2f gap_pair %10.2f se_pair %9.2f t_pair %9.4f p_pair
di as txt "{hline 70}"
di as txt "The estimated gap is essentially identical. The standard error is much"
di as txt "smaller in the paired test, so the t-statistic is much larger."
di as txt ""
di as txt "Reason: the unpaired test puts all the variation between hotels into the"
di as txt "noise. A 5-star hotel at 3,000 EUR and a 2-star at 600 EUR differ by far"
di as txt "more than any country effect, and that spread inflates the standard error."
di as txt "The paired test differences each hotel against itself, so hotel quality,"
di as txt "location and size all cancel out and only the country effect is left."
di as txt "This is also why the paired design is the one that supports a price"
di as txt "discrimination reading: it holds the product fixed."

*------------------------------------------------------------------------------
* 3.4 Comparing hotel categories (up to 3 stars vs 4-5 stars)
*------------------------------------------------------------------------------
di as res _n "=== 3.4 Price by hotel category ==="

gen byte upscale = (stars >= 4) if !missing(stars)
label define up 0 "1-3 stars" 1 "4-5 stars"
label values upscale up
label var upscale "Hotel category"

tabstat price, by(upscale) stat(n mean sd median) format(%9.2f)
ttest price, by(upscale)

di as txt ""
di as txt "Which test is appropriate here? UNPAIRED."
di as txt "A 3-star hotel and a 5-star hotel are different hotels. There is no"
di as txt "natural pairing between them, so there are no within-unit differences"
di as txt "to take. The paired test in 3.2 was available only because the SAME"
di as txt "hotel is observed from all six countries."

* Does the country gap itself differ by category? Not required by the brief,
* but it is the natural follow-up question and cheap to answer.
di as res _n "--- Country gap within each category ---"
ttest price if upscale==0, by(richer_country)
ttest price if upscale==1, by(richer_country)

*==============================================================================
* 4. ECONOMETRIC REGRESSION
*==============================================================================
di as res _n "=== 4.1 OLS, no clustering ==="

regress lnprice richer_country stars rating distance_center
estimates store m_noclust
scalar b_nc  = _b[richer_country]
scalar se_nc = _se[richer_country]

di as res _n "=== 4.2 OLS, standard errors clustered by hotel ==="

regress lnprice richer_country stars rating distance_center, vce(cluster hotel_id)
estimates store m_clust
scalar b_cl  = _b[richer_country]
scalar se_cl = _se[richer_country]

di as res _n "=== 4.3 Comparison and interpretation ==="
di as txt "{hline 72}"
di as txt "                         coefficient      s.e.         t"
di as txt "No clustering        " %12.4f b_nc %10.4f se_nc %9.2f b_nc/se_nc
di as txt "Clustered by hotel   " %12.4f b_cl %10.4f se_cl %9.2f b_cl/se_cl
di as txt "{hline 72}"
di as txt "The coefficient does not move: clustering changes inference, not the"
di as txt "point estimate. Only the standard error changes, because each hotel"
di as txt "appears six times and those six rows are not independent draws."
di as txt ""
di as txt "Which DIRECTION it moves depends on the regressor - report what you see:"
scalar ratio = se_cl/se_nc
di as txt "   clustered s.e. / plain s.e. = " %5.2f ratio
if ratio > 1 {
    di as txt "   -> clustering INFLATED the standard error."
}
else {
    di as txt "   -> clustering REDUCED the standard error."
}
di as txt ""
di as txt "The familiar rule 'clustering inflates standard errors' applies to a"
di as txt "regressor that is CONSTANT within cluster, where the correlated rows"
di as txt "carry no extra information and the plain s.e. double counts them."
di as txt ""
di as txt "richer_country is not like that. It VARIES within hotel: every hotel is"
di as txt "seen from 3 Western and 3 Eastern countries. The hotel-level part of the"
di as txt "error - whatever makes a hotel expensive beyond stars, rating and"
di as txt "distance - is common to all six of its rows, so it cancels out of the"
di as txt "within-hotel comparison that identifies the coefficient. Recognising"
di as txt "that correlation can therefore make the estimate look MORE precise,"
di as txt "not less, which is the mirror image of what happens in 3.1 vs 3.2."
di as txt ""
di as txt "Either way the clustered standard error is the one to report: the"
di as txt "independence assumption behind the plain s.e. is simply false here."

* Percentage effect of a Western request on the price.
local b = b_cl
if abs(`b') < 0.1 {
    local pct = `b'*100
    local method "coefficient x 100 (valid for small coefficients)"
}
else {
    local pct = 100*(exp(`b')-1)
    local method "100 x (exp(coefficient) - 1)"
}
di as txt ""
di as txt "Effect of a Western request on the price: " %6.2f `pct' "%"
di as txt "(computed as `method')"

* Robustness: hotel fixed effects. This is the regression analogue of the
* paired t-test - every time-invariant hotel characteristic is absorbed, so
* the coefficient is identified purely within hotel.
di as res _n "=== 4.4 Robustness: hotel fixed effects ==="
areg lnprice richer_country, absorb(hotel_id) vce(cluster hotel_id)
estimates store m_fe
di as txt "stars, rating and distance drop out: they are constant within hotel"
di as txt "and are absorbed by the fixed effects. The richer_country coefficient"
di as txt "here should be close to the paired t-test result in 3.2."

* Robustness: do breakfast and free cancellation explain the gap? If the
* Western offers are systematically better, part of the gap is product mix,
* not discrimination.
di as res _n "=== 4.5 Robustness: controlling for offer conditions ==="
areg lnprice richer_country breakfast free_cancel, absorb(hotel_id) vce(cluster hotel_id)
estimates store m_cond
di as txt "If the richer_country coefficient survives these controls, the gap is"
di as txt "not simply a different room or a different rate being shown."

* Combined table. esttab is user-written; skip silently if not installed.
capture which esttab
if _rc == 0 {
    esttab m_noclust m_clust m_fe m_cond using "$OUT/table_regressions.rtf", ///
        replace se star(* 0.10 ** 0.05 *** 0.01) ///
        mtitles("OLS" "Clustered" "Hotel FE" "FE + conditions") ///
        title("Determinants of ln(total price), Expedia, Milan") ///
        addnotes("Standard errors clustered by hotel in columns 2-4.")
    di as txt "regression table written to $OUT/table_regressions.rtf"
}
else {
    di as txt "esttab not installed - run: ssc install estout"
    estimates table m_noclust m_clust m_fe m_cond, b(%9.4f) se(%9.4f) stats(N r2)
}

*==============================================================================
* 5. NOTES FOR THE DISCUSSION SECTION
*==============================================================================
* Things to address in Phase IV, with the numbers this do-file produced:
*
*  - Product mix. Does the cheapest room differ by country? Section 4.5 tests
*    breakfast and cancellation; anything else (room type, bed, refundability
*    tiers) is not observed and is a limitation.
*  - Currency and rounding. Prices in HUF, RON or BGN were converted with one
*    ECB snapshot. Platform FX markup and psychological rounding in the local
*    currency can both create a gap that is not discrimination.
*  - Dynamic pricing. All six extractions were made in one afternoon precisely
*    to rule out day effects, but prices can still move within hours.
*  - Point of sale. If Expedia redirected to a local storefront, the comparison
*    is partly across storefronts, not only across IPs. See final_url in the
*    audit file.
*  - Availability selection. Hotels missing in some countries are excluded from
*    the paired test; if they are systematically cheap or expensive, the
*    balanced sample is not representative. Compare balanced==1 and balanced==0.
*  - One city, one platform, one date. External validity is limited.
*  - Price discrimination vs price differentiation: showing different prices by
*    geography is only discrimination if the underlying cost is the same.
*
* Quick check on the selection point:
qui summarize price if balanced==1
local m_bal = r(mean)
qui summarize price if balanced==0
local m_unb = r(mean)
di as txt _n "Mean price, balanced hotels: " %8.2f `m_bal' ///
             "   unbalanced: " %8.2f `m_unb'

log close
di as res _n "Done. Log and figures are in $OUT"
