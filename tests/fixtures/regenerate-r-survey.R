# Run from the repository root with the R survey package installed.
library(survey)

options(survey.lonely.psu = "fail", survey.adjust.domain.lonely = FALSE)
folder <- "tests/fixtures"
inputs <- read.csv(file.path(folder, "r-survey-input.csv"))
inputs$age_group <- factor(inputs$age_group, levels = c("Older", "Young"))
inputs$sex <- factor(inputs$sex, levels = c("Female", "Male"))

base_design <- svydesign(
  ids = ~psu, strata = ~stratum, weights = ~base_weight,
  nest = TRUE, data = inputs
)
age_targets <- data.frame(age_group = c("Older", "Young"), Freq = c(110, 190))
sex_targets <- data.frame(sex = c("Female", "Male"), Freq = c(165, 135))
raked <- rake(
  base_design, list(~age_group, ~sex), list(age_targets, sex_targets),
  control = list(epsilon = 1e-12, maxit = 1000)
)
inputs$weight <- as.numeric(weights(raked))
write.csv(
  data.frame(row = seq_len(nrow(inputs)), weight = inputs$weight),
  file.path(folder, "r-survey-weights.csv"), row.names = FALSE
)

# Record the already-matched controls on an independent R design. This
# exercises survey's weighted GREG residuals at the final calibration
# weights, so the oracle has the derivative appropriate for raking.
calibrated_design <- function(population) {
  design <- svydesign(
    ids = ~psu, strata = ~stratum, weights = ~weight,
    nest = TRUE, data = population
  )
  design <- calibrate(
    design, ~age_group + sex,
    population = c("(Intercept)" = 300, age_groupYoung = 190, sexMale = 135)
  )
  stopifnot(max(abs(as.numeric(weights(design)) - population$weight)) < 1e-9)
  design
}
raked_design <- calibrated_design(inputs)

age <- inputs$age_group
sex <- inputs$sex
domains <- list(
  c("Overall", "All respondents"), c("Age group", "Older"), c("Age group", "Young"),
  c("Sex", "Female"), c("Sex", "Male"),
  c("Age group x Sex", "Older / Female"), c("Age group x Sex", "Older / Male"),
  c("Age group x Sex", "Young / Female"), c("Age group x Sex", "Young / Male")
)
masks <- list(
  rep(TRUE, nrow(inputs)), age == "Older", age == "Young", sex == "Female",
  sex == "Male", age == "Older" & sex == "Female", age == "Older" & sex == "Male",
  age == "Young" & sex == "Female", age == "Young" & sex == "Male"
)

reference_rows <- function(design, stage, population = inputs, cells = masks) {
  rows <- lapply(seq_along(domains), function(i) {
    included <- cells[[i]] & !is.na(population$outcome)
    cell <- update(
      design,
      numerator = ifelse(included, population$outcome, 0),
      denominator = as.integer(included)
    )
    ratio <- svyratio(~numerator, ~denominator, cell)
    df <- degf(subset(cell, denominator > 0))
    base <- sum(as.numeric(weights(cell))[included])
    criterion <- if (df > 0) qt(.975, df) else NA_real_
    data.frame(
      stage = stage, table = domains[[i]][1], domain = domains[[i]][2],
      n = sum(included), n_missing = sum(cells[[i]] & is.na(population$outcome)),
      weighted_base = base, estimate = unname(coef(ratio)),
      standard_error = unname(SE(ratio)), degrees_of_freedom = df,
      margin_of_error = criterion * unname(SE(ratio))
    )
  })
  do.call(rbind, rows)
}

# One stratum now has one sampled PSU. Compare R's explicitly requested
# average policy, with every domain still evaluated on the full design.
keep <- !(inputs$stratum == "S1" & inputs$psu == 2)
singleton <- inputs[keep, ]
singleton_design <- svydesign(
  ids = ~psu, strata = ~stratum, weights = ~base_weight,
  nest = TRUE, data = singleton
)
options(survey.lonely.psu = "average")
singleton_masks <- lapply(masks, function(mask) mask[keep])
singleton_raked <- rake(
  singleton_design, list(~age_group, ~sex), list(age_targets, sex_targets),
  control = list(epsilon = 1e-12, maxit = 1000)
)
singleton$weight <- as.numeric(weights(singleton_raked))
singleton_raked_design <- calibrated_design(singleton)

write.csv(
  rbind(
    reference_rows(base_design, "base"),
    reference_rows(raked_design, "raked"),
    reference_rows(singleton_design, "singleton-average", singleton, singleton_masks),
    reference_rows(singleton_raked_design, "raked-singleton-average", singleton, singleton_masks)
  ),
  file.path(folder, "r-survey-estimates.csv"), row.names = FALSE
)
cat("Verified fixtures using survey", as.character(packageVersion("survey")), "\n")
