suppressPackageStartupMessages(library(survey))

options(survey.lonely.psu = "average", survey.adjust.domain.lonely = FALSE)
folder <- commandArgs(trailingOnly = TRUE)[1]
data <- read.csv(file.path(folder, "respondents.csv"), colClasses = c(stratum = "character", psu = "character"))
controls <- read.csv(file.path(folder, "controls.csv"))
python <- read.csv(file.path(folder, "python-estimates.csv"))
stopifnot(nrow(python) == 60L, !anyDuplicated(python$cell_id))

base <- svydesign(ids = ~psu, strata = ~stratum, weights = ~base_weight, nest = TRUE, data = data)
age <- subset(controls, factor == "age_group")
sex <- subset(controls, factor == "sex")
sample_margins <- list(~age_group, ~sex)
targets <- list(
  data.frame(age_group = age$level, Freq = age$target),
  data.frame(sex = sex$level, Freq = sex$target)
)
raked <- rake(base, sample_margins, targets, control = list(epsilon = 1e-10, maxit = 1000))
data$weight <- as.numeric(weights(raked))
weighted <- svydesign(ids = ~psu, strata = ~stratum, weights = ~weight, nest = TRUE, data = data)
calibrated <- calibrate(weighted, sample_margins, targets)
stopifnot(max(abs(as.numeric(weights(calibrated)) - data$weight)) < 1e-8)

checks <- lapply(seq_len(nrow(python)), function(i) {
  cell <- python[i, ]
  levels <- strsplit(cell$domain, " / ", fixed = TRUE)[[1]]
  domain <- switch(
    cell$table,
    "Overall" = rep(TRUE, nrow(data)),
    "Age group" = data$age_group == levels[1],
    "Sex" = data$sex == levels[1],
    "Age group x Sex" = data$age_group == levels[1] & data$sex == levels[2],
    "Race and ethnicity" = data$race_ethnicity == levels[1],
    "Age group x Race and ethnicity" = data$age_group == levels[1] & data$race_ethnicity == levels[2],
    stop(paste("Unknown table", cell$table))
  )
  selected <- domain & !is.na(data$outcome)
  design <- update(
    calibrated, numerator = ifelse(selected, data$outcome, 0),
    denominator = as.integer(selected)
  )
  statistic <- svyratio(~numerator, ~denominator, design)
  df <- degf(subset(design, denominator == 1))
  stopifnot(sum(selected) == cell$n, df == cell$degrees_of_freedom)
  c(estimate = as.numeric(coef(statistic)), se = as.numeric(SE(statistic)))
})
reference <- do.call(rbind, checks)
python_weights <- read.csv(file.path(folder, "python-weights.csv"))$weight
differences <- c(
  max_weight_relative_difference = max(abs(python_weights - data$weight) / data$weight),
  max_estimate_absolute_difference = max(abs(python$estimate - reference[, "estimate"])),
  max_se_absolute_difference = max(abs(python$standard_error - reference[, "se"]))
)
print(differences, digits = 12)
tolerance <- 1e-9
stopifnot(all(differences < tolerance))
survey_version <- as.character(packageVersion("survey"))
evidence <- data.frame(
  r_version = as.character(getRversion()),
  survey_version = survey_version,
  cell_count = nrow(python),
  tolerance = tolerance,
  as.list(differences)
)
write.csv(evidence, file.path(folder, "r-reference.csv"), row.names = FALSE)
cat("R survey", survey_version, "matched", nrow(python), "Washington cells\n")
