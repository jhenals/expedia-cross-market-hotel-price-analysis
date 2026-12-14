*==============================================================================
* DIGITAL MARKETS & PRICE DISCRIMINATION - PHASE III ANALYSIS
* Group 2 (Subol, Yihdego)
* Expedia.com, Milan, 25 Jan to 1 Feb 2027 (7 nights, 2 adults)
*
* Question: do Western countries see higher prices than Eastern countries
* for the same hotels?
*
* Part 1. Data preparation         Part 4. OLS regressions
* Part 2. Descriptive analysis     Part 5. Extra analysis and robustness
* Part 3. t-tests                  Part 6. Conclusions and limitations
*
* Parts 1-4 follow the course example do-file, in the same order and with the
* same checks. The "size of the effect" and elasticity sections at the end of
* Part 4, Regression 4 and all of Part 5 are our EXTRAS.
*
* Input : dataset_expedia.xlsx or .csv (one row per hotel x country)
* Output: log file, figures and tables in the "output" folder
*==============================================================================

clear all
set more off 
capture log close
set scheme s1color

* Set the working directory to the folder with this do-file and the dataset:
* cd "C:\Users\...\Digital Economics\Phase 3"

* Create the output folder and open the log
global OUT "output"
capture mkdir "$OUT"
log using "$OUT/phase3_analysis.log", replace text

* Import the data (Excel file if available, otherwise csv)
capture confirm file "dataset_expedia.xlsx"
if !_rc {
    import excel using "dataset_expedia.xlsx", firstrow clear
}
else {
    import delimited "dataset_expedia.csv", clear varnames(1) encoding(UTF-8)
}


*==============================================================================
* PART 1: DATA PREPARATION
*==============================================================================
* 119 hotels x 6 countries = 714 rows.
* price          = total price in EUR of the cheapest room (key variable)
* richer_country = 1 for Italy, France, Germany; 0 for Hungary, Romania, Bulgaria

* Convert to numeric any variable imported as text
foreach v in price stars rating n_reviews distance_center distance_station ///
             breakfast free_cancel hotel_id country_id richer_country {
    capture confirm numeric variable `v'
    if _rc {
        destring `v', replace force
    }
}

* Labels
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

* Variable overview
describe

* Long format: each hotel has 6 rows, one per country
sort hotel_id country_id
list hotel_id country_id stars price in 1/12, sepby(hotel_id)

* Log of price: coefficients can be read as percentage changes
gen ln_price = log(price)
label var ln_price "ln(total price)"

* Dummy for 4-5 star hotels (missing stars stay missing)
gen byte high_category = (stars >= 4) if !missing(stars) 
label define up 0 "Up to 3.5 stars" 1 "4-5 stars"
label values high_category up
label var high_category "Hotel category: 4 stars or more"

* Hotels with a price in all 6 countries (needed for the paired test)
bysort hotel_id: egen n_price = count(price)
gen byte balanced = (n_price == 6)
label var balanced "Hotel priced in all 6 countries"
tab balanced if country_id == 1


*==============================================================================
* PART 2: DESCRIPTIVE ANALYSIS
*==============================================================================

* Summary statistics
summarize price stars rating n_reviews distance_center distance_station ///
          breakfast free_cancel

* --- Outlier check ---
* The mean is above the median: a few expensive hotels pull it up
summarize price, detail
scalar p99 = r(p99)
scalar pmin = r(min)
scalar pmax = r(max)

* Hotels with the lowest and the highest price
list hotel_id hotel_name country_id stars price ///
     if price == pmin | price == pmax, abbreviate(12) noobs

* Impossible values (should be 0)
count if price <= 0

* Prices above the 99th percentile
count if price > p99 & !missing(price)

* These are the 6 rows of one 5-star hotel (Park Hyatt Milano). It is expensive
* from every country, so it is a real price and we keep it (see also 5.8).

* --- Average price by group and by country ---
bysort richer_country: summarize price
tabstat price, by(country_id) stat(n mean sd min p25 median p75 max) ///
        format(%9.2f) columns(statistics)

* Hotels by category (one country only, so each hotel is counted once)
tab stars if country_id == 1
tab high_category if country_id == 1

* Figure 1: price distribution with kernel density (course example)
* The histogram splits prices into intervals (bars): a tall bar means that many
* prices fall in that interval. The KERNEL DENSITY is a "smoothed histogram":
* where the line is high, many prices are concentrated (area under it = 1).
* Result: most prices are between about 500 and 2,000 EUR, with a long tail to
* the right (skewed). This is one reason to use the log of price.
histogram price, bin(30) percent ///
    kdensity kdenopts(lwidth(medthick)) ///
    title("Price Distribution with Density Line") ///
    subtitle("Expedia, Milan, 7 nights, 2 adults, 6 countries pooled") ///
    xtitle("Total price for the stay (EUR)") ytitle("Percent of observations") ///
    note("Source: own collection. One observation = one hotel seen from one country.") ///
    name(hist_line, replace)
graph export "$OUT/fig1_price_histogram.png", replace width(1600)

* Figure 3: log price distribution, Western vs Eastern countries
twoway ///
    (kdensity ln_price if richer_country == 1, color(blue%30) lcolor(blue) recast(area)) ///
    (kdensity ln_price if richer_country == 0, color(red%30) lcolor(red) recast(area)), ///
    legend(order(1 "Western EU (Blue)" 2 "Eastern EU (Red)") rows(1)) ///
    title("Comparing Distributions: Western vs Eastern") ///
    subtitle("Same hotels, same dates, same platform") ///
    xtitle("Log of price") ytitle("Density") name(density_we, replace)
graph export "$OUT/fig3_lnprice_density_by_group.png", replace width(1600)

* How to read it (course example): the curves show the (log) price of the SAME
* 119 hotels, seen from Western (blue) and Eastern (red) countries.
* - If the blue curve is shifted to the RIGHT, Western countries see HIGHER prices.
* - The width of each curve shows how different prices are across hotels.
* - Where the curves overlap, East and West see similar prices.
* Result: the two curves almost coincide. The West-East gap is small compared
* with the price differences between hotels, so the unpaired test cannot see it.


*==============================================================================
* PART 3: T-TESTS
*==============================================================================

* --- Test A: unpaired t-test --------------------------------
* H0: mean price is the same in Western and Eastern countries, no price discrimination
* Ha: the means are different (5% significance level)
* Stata reports Eastern - Western, so a negative value means West is dearer.
ttest price, by(richer_country)

scalar gap_unp = r(mu_2) - r(mu_1)
scalar se_unp  = r(se)
scalar t_unp   = -r(t)
scalar p_unp   = r(p)

* Result: gap of about 47 EUR, t = -0.49, p = 0.62. We cannot reject H0.
* Prices vary a lot between hotels, so the standard error is large. The test
* also ignores that both groups contain the same hotels.

* --- Test B: paired t-test ----------------------------------
* Each hotel is compared with ITSELF, in 3 steps (as in the course example):
*   STEP 1. For each hotel: average of the 3 Western prices -> price_west
*                           average of the 3 Eastern prices -> price_east
*   STEP 2. Difference for each hotel: diff = price_west - price_east
*   STEP 3. Test whether the average of diff (over the 119 hotels) is zero
* The hotel's own price level (2 stars or 5 stars) disappears when we subtract
* it from itself: less noise, so a smaller standard error.
* H0: the average difference is zero (no price discrimination)
preserve

keep if balanced
keep hotel_id richer_country price

* Mean price of each hotel in the Western and in the Eastern countries
collapse (mean) price, by(hotel_id richer_country)

* One row per hotel (price1 = West, price0 = East)
reshape wide price, i(hotel_id) j(richer_country)
rename price1 price_west
rename price0 price_east
label var price_west "Mean price, 3 Western countries"
label var price_east "Mean price, 3 Eastern countries"

* Difference for each hotel
gen diff = price_west - price_east
label var diff "Western minus Eastern, same hotel (EUR)"
list hotel_id price_west price_east diff in 1/5

* Test that the average difference is zero
ttest diff == 0

scalar gap_pair = r(mu_1)
scalar se_pair  = r(se)
scalar t_pair   = r(t)
scalar p_pair   = r(p)

* Equivalent test using the two columns
ttest price_west == price_east

* Save the data with one row per hotel
save "$OUT/expedia_wide.dta", replace

restore

* Compare the two tests (gap = West - East)
di as txt _n "{hline 70}"
di as txt "                      gap (EUR)      s.e.         t          p"
di as txt "A. Unpaired       " %10.2f gap_unp  %10.2f se_unp  %9.2f t_unp  %10.4f p_unp
di as txt "B. Paired         " %10.2f gap_pair %10.2f se_pair %9.2f t_pair %10.4f p_pair
di as txt "{hline 70}"

* Result: the gap is the SAME in A and B (47 EUR). This is a mathematical
* identity: the mean of a difference equals the difference of the means.
* But the standard error of B is much smaller (7.56 instead of 95), so
* t = 6.22 and p < 0.05. We reject H0: the same hotel costs more from the West.

* --- Test C: hotel category up to 3.5 stars vs 4-5 stars --------------
* Unpaired, because the two groups contain different hotels. We use one row per
* hotel (its mean price), so that each hotel is counted once.
tabstat price, by(high_category) stat(n mean sd median) format(%9.2f)

preserve
collapse (mean) price high_category, by(hotel_id)
label values high_category up
ttest price, by(high_category)
restore
* Result: 4-5 star hotels cost about 616 EUR more (p = 0.01).


*==============================================================================
* PART 4: OLS REGRESSIONS
*==============================================================================
* Regression adds control variables and gives the gap in percentage.

* --- Regression 1: country dummy only ---
* Same gap and t-statistic as Test A (opposite sign).
regress price richer_country

* --- Regression 2: add hotel characteristics ---
* Correlation between the explanatory variables: richer_country is uncorrelated
* with stars, rating and distance, because every country sees the same hotels.
corr richer_country stars rating distance_center breakfast

* Outliers (course note): always check potential outliers. The course suggests
* winsor2 ln_price, cuts(1 99). We checked outliers in Part 2 and we re-estimate
* without the extreme values in 5.8: the result does not change.
*
* Model: ln(price) = b0 + b1 richer_country + b2 stars + b3 rating + b4 distance + e
* Interpretation (ceteris paribus = all else equal): b1 is the "location
* premium", the Western premium for two hotels with the same stars, rating and
* distance. A coefficient of 0.10 means about +10% on the price.
* NOTE: coefficient x 100 is a good approximation of the % change only for SMALL
* coefficients (below about 0.1). For larger ones use 100*(exp(b) - 1).
regress ln_price richer_country stars rating distance_center
estimates store m_ols
scalar b_nc  = _b[richer_country]
scalar se_nc = _se[richer_country]

* --- Regression 3: standard errors clustered by hotel ---
* Each hotel appears 6 times. Its 6 rows are NOT independent (same hotel, same
* hidden quality), but Regression 2 treats them as 714 independent rows. In
* reality we have only 119 different hotels. vce(cluster hotel_id) tells Stata
* that the 6 rows of each hotel belong together.
regress ln_price richer_country stars rating distance_center, vce(cluster hotel_id)
estimates store m_clust
scalar b_cl  = _b[richer_country]
scalar se_cl = _se[richer_country]

di as txt _n "{hline 66}"
di as txt "                         coefficient      s.e.         t"
di as txt "No clustering        " %12.4f b_nc %10.4f se_nc %9.2f b_nc/se_nc
di as txt "Clustered by hotel   " %12.4f b_cl %10.4f se_cl %9.2f b_cl/se_cl
di as txt "{hline 66}"

* Clustering does not change the coefficients. It makes the standard errors
* (and so t and p) RELIABLE. They can go up or down:
* - stars, rating, distance: UP (they are the same in the 6 rows of a hotel)
* - richer_country: DOWN, from 0.026 to 0.005 (it changes inside each hotel, so
*   the hotel's own price level cancels out, as in the paired test)
* Result: richer_country is now statistically significant (t = 8.15).

*------------------------------------------------------------------------------
* FROM HERE ON: OUR EXTRAS (beyond the course example)
*------------------------------------------------------------------------------

* --- Size of the effect (semi-elasticity) ---
* Significance says that the gap is not zero. The SIZE says how big it is.
* Our model is log-level: ln(price) = a + b*x. Here b is a SEMI-ELASTICITY:
* if x increases by 1 UNIT, the price changes by about 100*b %.
* Exact % effect: 100*(exp(b) - 1). richer_country is a dummy (0 -> 1), so b is
* the % gap between a Western and an Eastern request.
di as txt _n "Effect of a Western request on the price:"
di as txt "  approx. (coefficient x 100)      : " %5.2f 100*b_cl " %"
di as txt "  exact   (100 x (exp(coef) - 1))  : " %5.2f 100*(exp(b_cl)-1) " %"
nlcom (pct_west: 100*(exp(_b[richer_country]) - 1))

* % change in price for one more star, rating point or km from the centre
nlcom (pct_star:   100*(exp(_b[stars]) - 1)) ///
      (pct_rating: 100*(exp(_b[rating]) - 1)) ///
      (pct_km:     100*(exp(_b[distance_center]) - 1))
* Result: Western request +4.02% (95% CI 3.0% to 5.0%). One more star +46%,
* one more rating point +32%, one more km from the Duomo -2.5%.

* --- Log-log model (elasticities) ---
* Now x is also in logs: ln(price) = a + b*ln(x).
* Here b is an ELASTICITY: if x increases by 1%, the price changes by about b %.
*   b > 1     : the price reacts MORE than proportionally to x
*   0 < b < 1 : the price reacts LESS than proportionally to x
*   b < 0     : the price goes DOWN when x goes up
* richer_country stays a dummy (ln(0) does not exist): its coefficient is still
* a semi-elasticity (about +4%).
gen ln_distance = ln(distance_center)
gen ln_rating   = ln(rating)
label var ln_distance "ln(distance from the Duomo)"
label var ln_rating   "ln(review score)"
regress ln_price richer_country stars ln_rating ln_distance, vce(cluster hotel_id)
estimates store m_loglog

* Exact effect of a larger change in x: % change in price = 100*((1 + change)^b - 1)
scalar e_rat  = _b[ln_rating]
scalar e_dist = _b[ln_distance]
di as txt _n "{hline 66}"
di as txt "ELASTICITIES (log-log model)          rating    distance"
di as txt "Elasticity (b)                    " %9.3f scalar(e_rat) %12.3f scalar(e_dist)
di as txt "x +1%   -> % change in price      " %9.2f 100*(1.01^scalar(e_rat)-1) %12.2f 100*(1.01^scalar(e_dist)-1)
di as txt "x +10%  -> % change in price      " %9.2f 100*(1.10^scalar(e_rat)-1) %12.2f 100*(1.10^scalar(e_dist)-1)
di as txt "Distance doubles (e.g. 1 -> 2 km) -> % change in price: " %6.2f 100*(2^scalar(e_dist)-1)
di as txt "{hline 66}"
* Result (final run):
* - Rating: elasticity 1.65. A 10% higher rating (e.g. 8.0 -> 8.8) means a price
*   about 17% higher. The price reacts MORE than proportionally to the rating.
* - Distance: elasticity -0.27. 10% farther from the Duomo means about 2.5% lower;
*   twice as far (1 -> 2 km, or 10 -> 20 km) means about 17% lower. So distance
*   matters a lot near the centre and little far away.
* - This model fits better than Regression 3 (R-squared 0.69 vs 0.54).
* - The Western premium does not change: +4%.

* --- Regression 4: add breakfast (extra) ---
* Checks that the gap is not due to breakfast being included more often in
* Western offers.
regress ln_price richer_country stars rating distance_center breakfast, ///
        vce(cluster hotel_id)
estimates store m_bkf
* Result: the Western premium is almost unchanged (0.038) and significant.
* Breakfast is not significant (p = 0.58).


*==============================================================================
* PART 5: EXTRA ANALYSIS AND ROBUSTNESS
*==============================================================================

* --- 5.1 Data quality checks ---
* (a) No duplicates: each hotel x country appears once
duplicates report hotel_id country_id

* (b) Hotel characteristics are the same in all 6 rows of a hotel
*     (0.0001 allows for rounding in stored decimals)
foreach v in stars rating n_reviews distance_center distance_station {
    quietly egen sd_`v' = sd(`v'), by(hotel_id)
    quietly count if sd_`v' > 0.0001 & !missing(sd_`v')
    di as txt "Rows where `v' differs within a hotel: " r(N)
    drop sd_`v'
}

* (c) Coding of richer_country
tab country_id richer_country

* (d) Extraction time by country, converted from UTC to Italian time.
*     All searches were made within about 70 minutes, to limit dynamic pricing.
capture confirm string variable extraction_time
if !_rc {
    gen double ext_utc = clock(subinstr(substr(extraction_time,1,19),"T"," ",1), "YMDhms")
    gen double ext_rome = ext_utc + msofhours(1)
    format ext_utc ext_rome %tcDD_Mon_CCYY_HH:MM:SS
    label var ext_rome "Extraction time (Rome)"
}

capture confirm variable ext_rome
if !_rc {
    preserve
        collapse (min) first = ext_rome (max) last = ext_rome, by(country_id)
        format first last %tcDD_Mon_HH:MM:SS
        list country_id first last, noobs
    restore
}

* (e) Share of hotels with exactly the same price in two countries.
*     Hungary, Romania and Bulgaria always show identical prices.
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

* (f) Offer conditions by country and by group
tabstat breakfast free_cancel, by(country_id) stat(mean n) format(%9.3f)
tabstat breakfast free_cancel, by(richer_country) stat(mean n) format(%9.3f)

* (g) Currency of the website: EUR for the Western countries, USD for the
*     Eastern ones (converted to EUR in price). The currency split is identical
*     to the West/East split, which is the main limitation (see Part 6).
gen str3 currency = cond(inlist(country_id, 1, 2, 3), "EUR", "USD")
label var currency "Storefront currency"
tab country_id currency

* --- 5.2 Extra figures ---
* Figure 2: log prices are more symmetric than prices
histogram ln_price, bin(30) percent kdensity kdenopts(lwidth(medthick)) ///
    title("Distribution of log prices") xtitle("ln(total price)")
graph export "$OUT/fig2_lnprice_histogram.png", replace width(1600)

* Figure 4: average price by country, % difference from Italy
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

* --- 5.3 More on the paired test ---
* One row per hotel, as in Test B, with price and log price
preserve
keep if balanced
keep hotel_id richer_country price ln_price
collapse (mean) price ln_price, by(hotel_id richer_country)
reshape wide price ln_price, i(hotel_id) j(richer_country)
rename price1    price_west
rename price0    price_east
rename ln_price1 ln_west
rename ln_price0 ln_east
gen diff = price_west - price_east
label var diff "Western minus Eastern, same hotel (EUR)"
summarize diff, detail

* Percentage gap for each hotel. The median (0.6%) is far below the mean (4.2%):
* the average is driven by a minority of hotels with large gaps.
gen gap_pct = 100 * (price_west / price_east - 1)
label var gap_pct "Western minus Eastern, same hotel (%)"
summarize gap_pct, detail
count if abs(gap_pct) < 1
di as txt "Hotels with a gap below 1% (could be exchange rate/rounding): " r(N)
count if gap_pct > 5
di as txt "Hotels more than 5% dearer from the West: " r(N)

* Number of hotels dearer from each side, and Wilcoxon signed-rank test
* (does not assume a normal distribution)
count if diff > 0
local npos = r(N)
count if diff < 0
local nneg = r(N)
count if diff == 0
local nzero = r(N)
di as txt "Hotels dearer from West: `npos'  dearer from East: `nneg'  equal: `nzero'"
signrank price_west = price_east

* Figure 6: distribution of the price difference within hotels
histogram diff, bin(30) percent ///
    xline(0, lpattern(dash) lcolor(gs8)) ///
    title("Within-hotel price difference, Western minus Eastern") ///
    xtitle("EUR") ///
    note("Mass to the right of zero = the same hotel costs more from a Western country.")
graph export "$OUT/fig6_paired_difference.png", replace width(1600)
restore

* --- 5.4 More controls: number of reviews and distance from the station ---
gen ln_reviews = ln(1 + n_reviews)
label var ln_reviews "ln(1 + number of reviews)"
regress ln_price richer_country stars rating ln_reviews distance_center ///
        distance_station, vce(cluster hotel_id)
estimates store m_ext

* --- 5.5 Hotel fixed effects ---
* Controls for everything constant within a hotel, observed or not. Stars,
* rating and distance drop out because they do not vary within a hotel.
xtset hotel_id country_id
xtreg ln_price richer_country, fe vce(cluster hotel_id)
estimates store m_fe

* --- 5.6 Country by country ---
* Each coefficient is the gap relative to Italy (base category)
xtreg ln_price ib1.country_id, fe vce(cluster hotel_id)
estimates store m_cty

* H0: Italy = France = Germany (not rejected, p = 0.86)
test 2.country_id 3.country_id

* Without Italy, the home market of the hotels: the gap is unchanged
xtreg ln_price richer_country if country_id != 1, fe vce(cluster hotel_id)
estimates store m_noIT

* --- 5.7 Offer conditions ---
* Checks that the gap is not due to a better offer (free cancellation) shown to
* Western countries, now with hotel fixed effects. Breakfast: see Regression 4.
xtreg ln_price richer_country free_cancel, fe vce(cluster hotel_id)
estimates store m_cond

* --- 5.8 Outliers ---
* (a) Winsorize log price at the 1st and 99th percentiles
quietly _pctile ln_price, p(1 99)
local p1  = r(r1)
local p99 = r(r2)
gen ln_price_w = ln_price
replace ln_price_w = `p1'  if ln_price < `p1'  & !missing(ln_price)
replace ln_price_w = `p99' if ln_price > `p99' & !missing(ln_price)
label var ln_price_w "ln(price), winsorized 1-99"

regress ln_price_w richer_country stars rating distance_center, vce(cluster hotel_id)
estimates store m_wins

* --- 5.9 Is the gap different for 4-5 star hotels? ---
* Result: the interaction is not significant (p = 0.15), so no clear difference.
xtreg ln_price i.richer_country##i.high_category, fe vce(cluster hotel_id)
estimates store m_cat

* --- 5.10 Only hotels within 10 km of the Duomo ---
count if country_id == 1 & distance_center > 10 & !missing(distance_center)
di as txt "Hotels more than 10 km from the Duomo: " r(N)
xtreg ln_price richer_country if distance_center <= 10, fe vce(cluster hotel_id)
estimates store m_near

* --- 5.11 Summary table of the regressions ---
estimates table m_ols m_clust m_ext m_fe m_noIT m_cond m_wins m_near, ///
    keep(richer_country stars rating ln_reviews distance_center ///
         distance_station free_cancel) ///
    b(%9.4f) se(%9.4f) stats(N r2) varwidth(18)



*==============================================================================
* PART 6: CONCLUSIONS AND LIMITATIONS
*==============================================================================
* Western countries see prices about 4% higher for the same hotels. The result
* holds with controls, hotel fixed effects, without Italy and without outliers.
*
* Limitations:
* - Website and currency: Western searches used national Expedia sites in EUR,
*   Eastern searches used expedia.com in USD. We cannot separate the effect of
*   location from the effect of website and currency, so the gap is not proof
*   of price discrimination by location.
* - Exchange rate: a conversion margin could explain gaps below about 1% (about
*   half of the hotels), but not the larger ones.
* - Eastern prices: the three Eastern countries show identical prices, so they
*   are not three independent observations.
* - Offers: room type and other rate conditions are not observed.
* - Timing: prices may change even within the 70 minutes of data collection.
* - Sample: hotels with missing stars, rating or reviews are excluded, and we
*   study one city, one platform and one week.

log close
di as res _n "Done. Log, figures and tables are in $OUT"
