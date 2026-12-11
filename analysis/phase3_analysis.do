*==============================================================================
* DIGITAL MARKETS & PRICE DISCRIMINATION - PHASE III ANALYSIS
* Group 2  -  Expedia.com  -  Milan, 25 Jan to 1 Feb 2027 (7 nights, 2 adults)
* Subol, Yihdego
*------------------------------------------------------------------------------
* ROADMAP. We answer ONE question: "Do requests from Western countries
* (IT, FR, DE) see higher prices than requests from Eastern countries
* (HU, RO, BG) for the SAME hotels?"
* We follow the structure of the course do-file. Each tool fixes a limit of
* the previous one:
*
*   0. Data checks       -> is the dataset clean enough to analyse?
*   1. Descriptives      -> what do prices look like?
*   2. t-test (unpaired) -> is there a gap between West and East?
*      t-test (paired)   -> same question, comparing each hotel with ITSELF
*   3. Regression (OLS)  -> how big is the gap (in %) and what else matters?
*   4. Robustness        -> hotel fixed effects, single countries, offer
*                           conditions, outliers, hotel categories
*
* Input : dataset_expedia.xlsx or .csv (one row per hotel x country, 6 rows per hotel)
* Output: output/phase3_analysis.log + figures (.png) + regression table
*==============================================================================

clear all
set more off
capture log close
set scheme s1color

*------------------------------------------------------------------------------
* PATHS
*------------------------------------------------------------------------------
* Put this do-file and dataset_expedia.csv in the SAME folder and set it as
* the working directory (File > Change Working Directory, or edit the line):
* cd "C:\Users\...\Digital Economics\Phase 3"

* The dataset can be either dataset_expedia.csv or dataset_expedia.xlsx.
capture confirm file "dataset_expedia.csv"
local has_csv = (_rc == 0)
capture confirm file "dataset_expedia.xlsx"
local has_xlsx = (_rc == 0)
if !`has_csv' & !`has_xlsx' {
    di as error "Cannot find dataset_expedia.csv or .xlsx in the working directory."
    exit 601
}

global OUT "output"
capture mkdir "$OUT"

log using "$OUT/phase3_analysis.log", replace text


*==============================================================================
* PART 0: DATA PREPARATION AND CHECKS
*==============================================================================
if `has_xlsx' {
    import excel using "dataset_expedia.xlsx", firstrow clear
}
else {
    import delimited "dataset_expedia.csv", clear varnames(1) encoding(UTF-8)
}

* Blank cells make Stata read a column as text. Force the numeric columns to
* be numbers (a blank cell becomes a missing value ".").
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
label var rating           "Average review score (1-10)"
label var n_reviews        "Number of reviews"
label var distance_center  "Distance from the Duomo (km)"
label var distance_station "Distance from Milano Centrale (km)"
label var breakfast        "Breakfast included"
label var free_cancel      "Free cancellation"

describe
sort hotel_id country_id

* Look at the data: each hotel appears 6 times, once for each country
* ("long" format). Rows 1-6 are hotel 1, rows 7-12 are hotel 2.
list hotel_id country_id stars price breakfast free_cancel in 1/12, sepby(hotel_id)

*------------------------------------------------------------------------------
* 0.1 New variables
*------------------------------------------------------------------------------
* Log of price: coefficients can be read as percentage changes.
gen ln_price = ln(price)
label var ln_price "ln(total price)"

* Log of the number of reviews: a few hotels have very many reviews, the log
* stops them from dominating. (+1 so that a hotel with 0 reviews is not lost.)
gen ln_reviews = ln(1 + n_reviews)
label var ln_reviews "ln(1 + number of reviews)"

* Hotel category dummy: 1 if 4 stars or more (4, 4.5, 5).
* "if !missing(stars)": a hotel without stars gets a MISSING value, not 0.
* (Writing "gen x = 0" then "replace x = 1 if stars >= 4" would wrongly put
*  hotels with missing stars in the low category.)
gen byte upscale = (stars >= 4) if !missing(stars)
label define up 0 "Up to 3.5 stars" 1 "4-5 stars"
label values upscale up
label var upscale "Hotel category: 4 stars or more"

* Extraction time. The scraper writes it in UTC ("2026-12-10T19:24:41+00:00").
* We convert it to a Stata date-time and to Italian time (UTC+1 in winter).
capture confirm string variable extraction_time
if !_rc {
    gen double ext_utc = clock(subinstr(substr(extraction_time,1,19),"T"," ",1), "YMDhms")
    gen double ext_rome = ext_utc + msofhours(1)
    format ext_utc ext_rome %tcDD_Mon_CCYY_HH:MM:SS
    label var ext_rome "Extraction time (Rome)"
}

*------------------------------------------------------------------------------
* 0.2 Checks required by the project brief (Phase II)
*------------------------------------------------------------------------------
* (a) No duplicated rows: each hotel x country appears once.
duplicates report hotel_id country_id

* (b) Every hotel has exactly 6 rows.
bysort hotel_id: gen n_rows = _N
tab n_rows

* (c) stars, rating, reviews and distances are the SAME in the 6 rows of a
*     hotel (they describe the hotel, not the request). sd = 0 means constant.
*     Stata stores decimals like 8.6 with tiny rounding errors, so a constant
*     variable can show an sd of 0.0000001: we only flag sd > 0.0001.
foreach v in stars rating n_reviews distance_center distance_station {
    quietly egen sd_`v' = sd(`v'), by(hotel_id)
    quietly count if sd_`v' > 0.0001 & !missing(sd_`v')
    di as txt "Rows where `v' differs within a hotel: " r(N)
    drop sd_`v'
}

* (d) richer_country is coded correctly (1 = IT, FR, DE; 0 = HU, RO, BG).
tab country_id richer_country

* (e) Hotels with a missing price in one of the 6 countries are marked:
*     they cannot be used in the paired test.
bysort hotel_id: egen n_price = count(price)
gen byte balanced = (n_price == 6)
label var balanced "Hotel priced in all 6 countries"

quietly count if country_id == 1
local n_hotels = r(N)
quietly count if balanced & country_id == 1
local n_bal = r(N)
di as txt _n "{hline 60}"
di as txt "Rows                       : " %6.0f _N
di as txt "Distinct hotels            : " %6.0f `n_hotels'
di as txt "Hotels priced in all 6     : " %6.0f `n_bal'
di as txt "{hline 60}"

* (f) Timing rule: all 6 extractions in the same half-day.
capture confirm variable ext_rome
if !_rc {
    preserve
        collapse (min) first = ext_rome (max) last = ext_rome, by(country_id)
        format first last %tcDD_Mon_HH:MM:SS
        list country_id first last, noobs
    restore
}

* (g) How often does a hotel get EXACTLY the same price in two countries?
*     Equal prices are normal (same price list). But two countries with the
*     same price for EVERY hotel, to the cent, may mean the same page was
*     captured twice: check the raw files before trusting that country.
preserve
    keep hotel_id country_id price
    reshape wide price, i(hotel_id) j(country_id)
    di as txt _n "Share of hotels with an identical price in the two countries"
    forvalues a = 1/5 {
        forvalues b = `=`a'+1'/6 {
            quietly count if price`a' == price`b' & !missing(price`a')
            local same = r(N)
            quietly count if !missing(price`a', price`b')
            di as txt "  country `a' vs `b': " %5.2f `same'/r(N)
        }
    }
restore

* (h) Offer conditions by country. Breakfast and free cancellation describe
*     the OFFER, so they can differ across countries. A share that is very
*     different in one single country is more likely a scraping problem
*     (e.g. a word read differently on one language version of the site)
*     than a real difference: check it before using these as controls.
tabstat breakfast free_cancel, by(country_id) stat(mean n) format(%9.3f)


*==============================================================================
* PART 1: DESCRIPTIVE ANALYSIS & PLOTS
*==============================================================================
summarize price stars rating n_reviews distance_center distance_station, detail

* By country, then by the West/East split
tabstat price, by(country_id) stat(n mean sd min p25 median p75 max) ///
        format(%9.2f) columns(statistics)
tabstat price ln_price, by(richer_country) stat(n mean sd median) format(%9.3f)

* Distribution by stars. We look only at the rows of one country (Italy),
* so that every hotel is counted ONCE.
tab stars if country_id == 1
tab upscale if country_id == 1

* GRAPH 1: Histogram with a continuous line (kernel density)
* The kernel density is a "smoothed histogram": where the line is high,
* many prices are concentrated. Prices are right-skewed (a few very
* expensive hotels), which is why the regression uses the log of the price.
histogram price, bin(30) percent ///
    kdensity kdenopts(lwidth(medthick)) ///
    title("Distribution of total prices, Expedia") ///
    subtitle("Milan, 7 nights, 2 adults, 6 request countries pooled") ///
    xtitle("Total price for the stay (EUR)") ytitle("Percent of observations") ///
    note("Source: own collection. One observation = one hotel seen from one country.")
graph export "$OUT/fig1_price_histogram.png", replace width(1600)

* GRAPH 2: the log transform makes the distribution much more symmetric.
histogram ln_price, bin(30) percent kdensity kdenopts(lwidth(medthick)) ///
    title("Distribution of log prices") xtitle("ln(total price)")
graph export "$OUT/fig2_lnprice_histogram.png", replace width(1600)

* GRAPH 3: OVERLAPPING DISTRIBUTIONS (Western vs Eastern)
* The curves show the SAME hotels, seen from the West (blue) and from
* the East (red). A blue curve shifted to the RIGHT = higher Western prices.
* With a gap of a few percent, the two curves will almost coincide: the
* distribution is dominated by the differences BETWEEN hotels, which is
* exactly why the unpaired test below cannot see the gap.
twoway ///
    (kdensity ln_price if richer_country == 1, color(blue%30) lcolor(blue) recast(area)) ///
    (kdensity ln_price if richer_country == 0, color(red%30) lcolor(red) recast(area)), ///
    legend(order(1 "Western (IT, FR, DE)" 2 "Eastern (HU, RO, BG)") rows(1)) ///
    title("Comparing distributions: Western vs Eastern") ///
    subtitle("Same hotels, same dates, same platform") ///
    xtitle("Log of price") ytitle("Density")
graph export "$OUT/fig3_lnprice_density_by_group.png", replace width(1600)

* GRAPH 4: mean log price by country, relative to Italy. Shows whether the
* West-East gap comes from all countries or from only one of them.
preserve
    collapse (mean) ln_price, by(country_id)
    quietly summarize ln_price if country_id == 1
    gen pct_vs_italy = 100 * (exp(ln_price - r(mean)) - 1)
    graph bar pct_vs_italy, over(country_id) ///
        title("Average price by country of request") ///
        subtitle("% difference from Italy, same hotels") ///
        ytitle("% vs Italy") blabel(bar, format(%4.1f))
    graph export "$OUT/fig4_price_by_country.png", replace width(1600)
restore

* GRAPH 5: box plot by country: an outlier or a bad conversion is obvious.
graph box price, over(country_id, label(angle(45))) ///
    title("Total price by country of request") ytitle("EUR")
graph export "$OUT/fig5_price_box_by_country.png", replace width(1600)


*==============================================================================
* PART 2: SIGNIFICANCE TESTING (T-TEST)
*==============================================================================

*------------------------------------------------------------------------------
* TEST A: UNPAIRED t-test (all Western prices against all Eastern prices)
*------------------------------------------------------------------------------
* All Western prices go in one box, all Eastern prices in another,
* and we compare the two averages. Each box contains ALL kinds of hotels,
* from 1 star to 5 stars, so prices vary a lot inside each box and the
* standard error is large: the test is "noisy".
* H0: Mean Price (Western) = Mean Price (Eastern)

ttest price, by(richer_country)

* ttest orders the groups 0 (Eastern) then 1 (Western): mu_2 - mu_1 = West - East
scalar gap_unp = r(mu_2) - r(mu_1)
scalar se_unp  = r(se)
scalar t_unp   = r(t)
scalar p_unp   = r(p)

* The same test on the balanced hotels only (the sample of the paired test).
* If every hotel is balanced, this is identical to the test above.
ttest price if balanced, by(richer_country)

*------------------------------------------------------------------------------
* TEST B: PAIRED t-test (each hotel is compared with itself)
*------------------------------------------------------------------------------
* For EACH hotel:
*   STEP 1. average of the 3 Western prices -> price_west
*           average of the 3 Eastern prices -> price_east
*   STEP 2. diff = price_west - price_east
*   STEP 3. test whether the AVERAGE of the diffs (over hotels) is zero
* The hotel's own price level disappears when we subtract it from itself:
* less noise, smaller standard error.
* Only hotels priced in ALL 6 countries are used (balanced == 1).

preserve
    keep if balanced
    keep hotel_id richer_country price ln_price
    collapse (mean) price ln_price, by(hotel_id richer_country)
    reshape wide price ln_price, i(hotel_id) j(richer_country)
    rename price1    price_west
    rename price0    price_east
    rename ln_price1 ln_west
    rename ln_price0 ln_east
    label var price_west "Mean price, 3 Western countries"
    label var price_east "Mean price, 3 Eastern countries"

    gen diff = price_west - price_east
    label var diff "Western minus Eastern, same hotel (EUR)"
    list hotel_id price_west price_east diff in 1/5

    summarize diff, detail

    * Step B3: H0: average of diff = 0
    ttest diff == 0
    scalar gap_pair = r(mu_1)
    scalar se_pair  = r(se)
    scalar t_pair   = r(t)
    scalar p_pair   = r(p)

    * Same test in LOGS: the gap as a (approximate) percentage of the price.
    * Expensive hotels no longer weigh more than cheap ones.
    gen diff_ln = ln_west - ln_east
    label var diff_ln "ln(West) - ln(East), same hotel"
    ttest diff_ln == 0

    * How many hotels are dearer from the West? The mean can be driven by a
    * few hotels with large gaps; these counts and the Wilcoxon signed-rank
    * test (which does not assume a normal distribution) check that.
    count if diff > 0
    local npos = r(N)
    count if diff < 0
    local nneg = r(N)
    count if diff == 0
    local nzero = r(N)
    di as txt "Hotels dearer from West: `npos'  dearer from East: `nneg'  equal: `nzero'"
    signrank price_west = price_east

    histogram diff, bin(30) percent ///
        xline(0, lpattern(dash) lcolor(gs8)) ///
        title("Within-hotel price difference, Western minus Eastern") ///
        xtitle("EUR") ///
        note("Mass to the right of zero = the same hotel costs more from a Western country.")
    graph export "$OUT/fig6_paired_difference.png", replace width(1600)

    * The transformed (wide) data, one row per hotel
    save "$OUT/expedia_wide.dta", replace
restore

*------------------------------------------------------------------------------
* Compare A and B
*------------------------------------------------------------------------------
di as txt _n "{hline 70}"
di as txt "                      gap (EUR)      s.e.         t          p"
di as txt "A. Unpaired       " %10.2f gap_unp  %10.2f se_unp  %9.2f t_unp  %10.4f p_unp
di as txt "B. Paired         " %10.2f gap_pair %10.2f se_pair %9.2f t_pair %10.4f p_pair
di as txt "{hline 70}"
* The gap is the SAME (with a balanced sample it is a mathematical identity:
* the mean of the differences equals the difference of the means).
* The standard error of B is much smaller, so the t-statistic is much larger.
* The unpaired test puts all the variation BETWEEN hotels into the noise:
* a 5-star hotel at 3,000 EUR and a 2-star at 500 EUR differ by far more than
* any country effect. The paired test compares each hotel with itself, so
* quality, location and size cancel out and only the country effect is left.
* This is also why the paired design supports a price discrimination
* reading: it holds the product fixed.

*------------------------------------------------------------------------------
* TEST C: hotel categories (up to 3.5 stars vs 4-5 stars)
*------------------------------------------------------------------------------
* Which test? UNPAIRED. A 3-star and a 5-star hotel are DIFFERENT hotels:
* there is no natural pair, so there is no within-hotel difference to take.
* (Test B was possible only because the same hotel is seen from 6 countries.)
*
* Careful: with the long data each hotel enters 6 times, so a t-test on all
* rows pretends we have 6 times more independent hotels than we have. We run it
* once on all rows (as in the course file), then on ONE row per hotel
* (its average price over the 6 countries), which is the correct version.

tabstat price, by(upscale) stat(n mean sd median) format(%9.2f)
ttest price, by(upscale)

preserve
    collapse (mean) price upscale, by(hotel_id)
    di as txt _n "Category test with one observation per hotel:"
    ttest price, by(upscale)
restore


*==============================================================================
* PART 3: ECONOMETRIC REGRESSION (OLS)
*==============================================================================

*------------------------------------------------------------------------------
* REGRESSION 1: only the country dummy
*------------------------------------------------------------------------------
* Same gap and same t-statistic as TEST A: the coefficient of richer_country
* is the difference between the two averages.
regress price richer_country

*------------------------------------------------------------------------------
* REGRESSION 2: the model of the brief, WITHOUT clustering
*------------------------------------------------------------------------------
* Correlation between the explanatory variables. richer_country is
* uncorrelated with everything by construction (same hotels in every
* country). distance_center and distance_station are very strongly
* correlated, so we put only one of them in the main model.
corr richer_country stars rating ln_reviews distance_center distance_station

* Model: ln(Price) = b0 + b1 RichCountry + b2 Stars + b3 Rating + b4 Distance + e
* b1 is the "location premium": a coefficient of 0.03 means about +3% for
* the same stars, rating and distance (ceteris paribus).
regress ln_price richer_country stars rating distance_center
estimates store m_ols
scalar b_nc  = _b[richer_country]
scalar se_nc = _se[richer_country]

*------------------------------------------------------------------------------
* REGRESSION 3: same model, standard errors CLUSTERED by hotel
*------------------------------------------------------------------------------
* Each hotel appears 6 times: its 6 rows are NOT independent (same hotel,
* same hidden quality), but Regression 2 treats them as independent
* observations. vce(cluster hotel_id) tells Stata that the 6 rows of each
* hotel belong together.
regress ln_price richer_country stars rating distance_center, vce(cluster hotel_id)
estimates store m_clust
scalar b_cl  = _b[richer_country]
scalar se_cl = _se[richer_country]

di as txt _n "{hline 66}"
di as txt "                         coefficient      s.e.         t"
di as txt "No clustering        " %12.4f b_nc %10.4f se_nc %9.2f b_nc/se_nc
di as txt "Clustered by hotel   " %12.4f b_cl %10.4f se_cl %9.2f b_cl/se_cl
di as txt "{hline 66}"
di as txt "clustered s.e. / plain s.e. = " %5.2f se_cl/se_nc
* Clustering does NOT change the coefficients, only the standard errors.
* For stars, rating and distance (CONSTANT within a hotel) the clustered
* s.e. go UP: the 6 rows carry the information of 1 hotel, not 6.
* For richer_country the clustered s.e. goes DOWN: richer_country VARIES
* within each hotel (3 Western + 3 Eastern rows), and the hotel's hidden
* quality is common to its 6 rows, so it cancels out of the comparison.
* Recognising this is the regression version of moving from Test A to
* Test B. Either way, the clustered s.e. is the one to report.

* Effect in %. Rule of the course: below about 0.1, coefficient x 100 is a
* good approximation; otherwise use 100 x (exp(b) - 1). nlcom gives the
* exact % with its own standard error and confidence interval.
nlcom (pct_west: 100*(exp(_b[richer_country]) - 1))

*------------------------------------------------------------------------------
* REGRESSION 4: more controls
*------------------------------------------------------------------------------
* Reputation is also the NUMBER of reviews, and a hotel near the station
* may be priced differently from one near the Duomo.
regress ln_price richer_country stars rating ln_reviews distance_center ///
        distance_station, vce(cluster hotel_id)
estimates store m_ext


*==============================================================================
* PART 4: ROBUSTNESS
*==============================================================================

*------------------------------------------------------------------------------
* 4.1 Hotel fixed effects (the regression version of the paired test)
*------------------------------------------------------------------------------
* A dummy for EVERY hotel absorbs everything that is constant within the
* hotel (stars, rating, location, but also what we do not observe: room
* size, brand, view...). richer_country is then estimated ONLY by comparing
* each hotel with itself. stars, rating, distance cannot be included: they
* never change within a hotel.
xtset hotel_id country_id
xtreg ln_price richer_country, fe vce(cluster hotel_id)
estimates store m_fe

*------------------------------------------------------------------------------
* 4.2 Country by country
*------------------------------------------------------------------------------
* Is the gap a West-East pattern, or is it driven by ONE country?
* Italy is the base category: each coefficient is the % gap vs Italy.
xtreg ln_price ib1.country_id, fe vce(cluster hotel_id)
estimates store m_cty

* Average West minus average East (Italy's coefficient is 0). Must equal
* the richer_country coefficient in 4.1.
lincom (2.country_id + 3.country_id)/3 - (4.country_id + 5.country_id + 6.country_id)/3

* Same price inside each group?   H0: IT = FR = DE    and    H0: HU = RO = BG
test 2.country_id 3.country_id
* (If HU, RO and BG have identical prices, as in our data, the three
*  coefficients are the same number and Stata reports F(0) with a missing
*  p-value: there is nothing to test, the three countries see one price.)
test 4.country_id = 5.country_id = 6.country_id

* Without Italy: is there still a West-East gap if we drop the home market?
* (Italy is the country of the hotels: a "domestic" price is a different
* story from discrimination against Eastern Europeans.)
xtreg ln_price richer_country if country_id != 1, fe vce(cluster hotel_id)
estimates store m_noIT

*------------------------------------------------------------------------------
* 4.3 Offer conditions (breakfast, free cancellation)
*------------------------------------------------------------------------------
* If Western requests were shown better offers (e.g. a refundable rate),
* part of the gap would be a different product, not discrimination.
* WARNING: check 0.2(h) first. If breakfast = 1 almost only in ONE country,
* the breakfast dummy is just a dummy for that country and its coefficient
* means nothing. In that case keep only free_cancel (first model).
xtreg ln_price richer_country free_cancel, fe vce(cluster hotel_id)
estimates store m_cond
xtreg ln_price richer_country free_cancel breakfast, fe vce(cluster hotel_id)
estimates store m_cond2

*------------------------------------------------------------------------------
* 4.4 Outliers
*------------------------------------------------------------------------------
* (a) Winsorizing, as suggested in the course file (winsor2 ln_price,
*     cuts(1 99)). Done by hand here, so no package is needed: values below
*     the 1st percentile are set to the 1st percentile, values above the
*     99th to the 99th.
quietly _pctile ln_price, p(1 99)
local p1  = r(r1)
local p99 = r(r2)
gen ln_price_w = ln_price
replace ln_price_w = `p1'  if ln_price < `p1'  & !missing(ln_price)
replace ln_price_w = `p99' if ln_price > `p99' & !missing(ln_price)
label var ln_price_w "ln(price), winsorized 1-99"

regress ln_price_w richer_country stars rating distance_center, vce(cluster hotel_id)
estimates store m_wins

* (b) Winsorizing row by row can cut the Eastern price of a luxury hotel but
*     not its Western price (or the opposite), which creates an artificial
*     gap. A cleaner check: drop WHOLE hotels whose average price is in the
*     top or bottom 1%, then re-run the fixed-effects model.
egen hotel_mean = mean(price), by(hotel_id)
quietly _pctile hotel_mean if country_id == 1, p(1 99)
gen byte trim_sample = inrange(hotel_mean, r(r1), r(r2))
tab trim_sample if country_id == 1
xtreg ln_price richer_country if trim_sample, fe vce(cluster hotel_id)
estimates store m_trim

*------------------------------------------------------------------------------
* 4.5 Is the gap different for upscale hotels?
*------------------------------------------------------------------------------
* The interaction richer_country x upscale measures how much LARGER (or
* smaller) the West-East gap is for 4-5 star hotels. upscale alone drops
* out (constant within hotel).
xtreg ln_price i.richer_country##i.upscale, fe vce(cluster hotel_id)
estimates store m_cat

*------------------------------------------------------------------------------
* 4.6 Summary table
*------------------------------------------------------------------------------
estimates table m_ols m_clust m_ext m_fe m_noIT m_cond m_wins m_trim, ///
    keep(richer_country stars rating ln_reviews distance_center ///
         distance_station free_cancel) ///
    b(%9.4f) se(%9.4f) stats(N r2) varwidth(18)

* Word table if esttab is installed (ssc install estout)
capture which esttab
if _rc == 0 {
    esttab m_ols m_clust m_ext m_fe m_noIT m_cond m_trim ///
        using "$OUT/table_regressions.rtf", replace se ///
        star(* 0.10 ** 0.05 *** 0.01) b(%9.4f) se(%9.4f) ///
        keep(richer_country stars rating ln_reviews distance_center ///
             distance_station free_cancel) ///
        mtitles("OLS" "Clustered" "More controls" "Hotel FE" ///
                "FE, no Italy" "FE + free canc." "FE, trimmed") ///
        title("Determinants of ln(total price), Expedia, Milan") ///
        addnotes("Standard errors clustered by hotel in all columns but the first.")
}


*==============================================================================
* PART 5: NOTES FOR THE DISCUSSION
*==============================================================================
* Could something other than price discrimination explain the gap?
*  - Storefront and currency. In our run, Hungarian, Romanian and Bulgarian
*    requests were all redirected to expedia.com and priced in USD (converted
*    to EUR at the daily rate), while IT, FR and DE got their national sites
*    in EUR. The gap is between storefronts, and an exchange-rate margin can
*    explain a gap below about 1% (about half the hotels), not the larger ones.
*  - Home market. If the gap comes mainly from Italy (Graph 4, 4.2), it may
*    reflect a domestic rate or Italian taxes shown differently, not
*    discrimination against Eastern Europe.
*  - Offer mix. Breakfast and free cancellation are controlled in 4.3; room
*    type, bed type and other rate conditions are not observed.
*  - Dynamic pricing. All 6 extractions were made within about 70 minutes on one afternoon (0.2 f),
*    but prices can still move within an hour.
*  - Point of sale. Expedia may redirect to a local storefront: the
*    comparison is then across storefronts, not only across IP addresses.
*  - One city, one platform, one date: limited external validity.

log close
di as res _n "Done. Log, figures and tables are in $OUT"
