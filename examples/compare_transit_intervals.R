# Compare independently sampled boarding surveys prepared by prepare_transit.py.
outcome <- "Waited more than 15 minutes"

read_wave <- function(path, csv_output) {
  problem <- function(line, column, fix) {
    stop(sprintf("%s:%d: %s: %s", path, line, column, fix), call. = FALSE)
  }
  lines <- readLines(path, encoding = "UTF-8", warn = FALSE)
  if (!length(lines)) problem(1L, "CSV", "add the header and interview rows")
  lines[1L] <- sub("^\ufeff", "", lines[1L], useBytes = TRUE)
  connection <- textConnection(lines, encoding = "UTF-8")
  widths <- count.fields(
    connection, sep = ",", quote = '"', comment.char = "", blank.lines.skip = FALSE
  )
  close(connection)
  if (length(widths) > length(lines) || is.na(tail(widths, 1L))) {
    complete <- which(!is.na(widths) & seq_along(widths) <= length(lines))
    problem(max(0L, complete) + 1L, "CSV", "close the quoted field")
  }
  ends <- which(!is.na(widths))
  starts <- c(1L, head(ends, -1L) + 1L)
  table <- read.table(
    text = lines, sep = ",", quote = '"', comment.char = "", header = FALSE,
    col.names = paste0("column", seq_len(max(1L, widths, na.rm = TRUE))),
    colClasses = "character", fill = TRUE, blank.lines.skip = FALSE,
    na.strings = NULL, encoding = "UTF-8"
  )
  keep <- Reduce(`|`, lapply(table, function(column) nzchar(trimws(column))))
  if (!any(keep)) problem(1L, "CSV", "add the header and interview rows")
  rows <- which(keep)
  header_row <- rows[1L]
  width <- widths[ends[header_row]]
  header <- trimws(unlist(table[header_row, seq_len(width)]))
  fields <- c(stratum = "stratum", psu = "psu", weight = "base_weight", ward = "Ward", answer = outcome)
  indices <- vapply(fields, function(field) {
    match <- which(tolower(header) == tolower(field))
    if (length(match) != 1L) {
      problem(starts[header_row], field, "include this column exactly once")
    }
    match
  }, integer(1L))
  rows <- rows[-1L]
  if (!length(rows)) problem(starts[header_row], "CSV", "add interview rows")
  bad <- which(widths[ends[rows]] != width)
  if (length(bad)) {
    row <- rows[bad[1L]]
    count <- widths[ends[row]]
    if (count < width) problem(starts[row], header[count + 1L], "include a field even when blank")
    problem(starts[row], "CSV", 'remove extra fields or quote weights such as "1,250"')
  }
  data <- setNames(table[rows, indices, drop = FALSE], names(fields))
  validate <- function(bad, field, fix) {
    if (any(bad)) problem(starts[rows[which(bad)[1L]]], fields[field], fix)
  }
  for (field in c("stratum", "psu", "ward")) {
    data[[field]] <- trimws(data[[field]])
    validate(!nzchar(data[[field]]), field, "enter the original code")
  }
  if (csv_output) {
    ward <- trimws(data$ward, whitespace = "[\\h\\v]")
    validate(grepl("^[=+@-]", ward), "ward",
             "choose Markdown output or use a ward code that does not start with =, +, -, or @")
  }
  weight <- trimws(data$weight)
  grouped <- grepl("^[0-9]{1,3}(,[0-9]{3})+(\\.[0-9]+)?$", weight)
  weight[grouped] <- gsub(",", "", weight[grouped], fixed = TRUE)
  data$weight <- suppressWarnings(as.numeric(weight))
  validate(!is.finite(data$weight) | data$weight <= 0, "weight",
           'enter a positive final rider-trip weight such as "1,250.50"')
  answer <- trimws(data$answer)
  validate(!answer %in% c("0", "1", ""), "answer", "enter 0, 1, or leave the field blank")
  data$answer <- ifelse(answer == "", NA_real_, as.numeric(answer))
  data
}

wave_estimates <- function(path, csv_output) {
  data <- read_wave(path, csv_output)
  psus <- lapply(split(data$psu, data$stratum), unique)
  singleton <- names(psus)[lengths(psus) < 2L]
  if (length(singleton)) {
    stop(sprintf("%s: stratum / psu: check the codes for %s. Include both sampled PSUs or resolve the singleton stratum.",
                 path, singleton[1L]), call. = FALSE)
  }
  design <- svydesign(ids = ~psu, strata = ~stratum, weights = ~weight, nest = TRUE, data = data)
  wards <- sort(unique(data$ward))
  estimates <- lapply(wards, function(ward) {
    valid <- data$ward == ward & !is.na(data$answer)
    cell <- update(design, yes = ifelse(valid, data$answer, 0), valid = as.integer(valid))
    df <- if (any(valid)) degf(subset(cell, valid == 1)) else 0
    if (df < 1) {
      stop(sprintf("%s: Ward %s needs answers from more than one PSU in a stratum.", path, ward),
           call. = FALSE)
    }
    ratio <- svyratio(~yes, ~valid, cell)
    variance <- as.numeric(vcov(ratio))
    if (!is.finite(variance) || variance <= 0) {
      stop(sprintf("%s: Ward %s has no positive variance for this outcome.", path, ward),
           call. = FALSE)
    }
    c(rate = as.numeric(coef(ratio)), variance = variance, df = df)
  })
  setNames(estimates, wards)
}

markdown_text <- function(value) {
  entities <- c("&" = "&amp;", "<" = "&lt;", ">" = "&gt;", "|" = "&#124;",
                "*" = "&#42;", "_" = "&#95;", "`" = "&#96;", "~" = "&#126;",
                "[" = "&#91;", "]" = "&#93;", "\\" = "&#92;")
  for (symbol in names(entities)) value <- gsub(symbol, entities[symbol], value, fixed = TRUE)
  gsub("[\r\n]+", "<br>", value)
}

write_report <- function(path, lines) {
  stage <- tempfile(tmpdir = dirname(path))
  on.exit(unlink(stage))
  writeLines(enc2utf8(lines), stage, useBytes = TRUE)
  if (!suppressWarnings(file.link(stage, path))) {
    if (file.exists(path)) {
      stop(sprintf("%s: output file already exists. Choose a new file.", path), call. = FALSE)
    }
    stop(sprintf("%s: could not save the report. Choose a new file in a writable folder.", path),
         call. = FALSE)
  }
}

args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 3L || !grepl("\\.(md|csv)$", args[3L])) {
  stop("Use Rscript --vanilla examples/compare_transit_intervals.R EARLIER.csv LATER.csv OUTPUT.md (or OUTPUT.csv).",
       call. = FALSE)
}
path <- args[3L]
if (file.exists(path)) {
  stop(sprintf("%s: output file already exists. Choose a new file.", path), call. = FALSE)
}
if (!dir.exists(dirname(path))) {
  stop(sprintf("%s: output folder does not exist. Choose an existing folder.", path), call. = FALSE)
}
if (!requireNamespace("survey", quietly = TRUE)) {
  stop("Install the R survey package, then rerun this example.", call. = FALSE)
}
suppressPackageStartupMessages(library(survey))
options(survey.lonely.psu = "fail", survey.adjust.domain.lonely = FALSE)

csv_output <- endsWith(path, ".csv")
earlier <- wave_estimates(args[1L], csv_output)
later <- wave_estimates(args[2L], csv_output)
wards <- names(earlier)
if (!setequal(wards, names(later))) {
  stop(sprintf("%s and %s: Ward: include the same ward codes in both waves.", args[1L], args[2L]),
       call. = FALSE)
}
rows <- lapply(wards, function(ward) {
  waves <- rbind(earlier[[ward]], later[[ward]])
  variance <- sum(waves[, "variance"])
  df <- variance^2 / sum(waves[, "variance"]^2 / waves[, "df"])
  change <- diff(waves[, "rate"])
  margin <- qt(.975, df) * sqrt(variance)
  c(change, change - margin, change + margin) * 100
})
results <- do.call(rbind, rows)

headers <- c("Ward code", "Change (percentage points)", "95% interval lower", "95% interval upper")
if (csv_output) {
  csv_wards <- paste0('"', gsub('"', '""', wards, fixed = TRUE), '"')
  numeric_fields <- lapply(seq_len(ncol(results)), function(i) {
    formatC(results[, i], digits = 6, format = "f", decimal.mark = ".")
  })
  rows <- do.call(paste, c(list(csv_wards), numeric_fields, list(sep = ",")))
  output <- c(paste0("\ufeff", paste(headers, collapse = ",")), rows)
} else {
  rows <- sprintf("| %s | %+.1f | %.1f | %.1f |",
                  markdown_text(wards), results[, 1L], results[, 2L], results[, 3L])
  output <- c(
    "# Change in waits over 15 minutes", "",
    sprintf("Compared <code>%s</code> with the earlier file <code>%s</code>.",
            markdown_text(basename(args[2L])), markdown_text(basename(args[1L]))),
    "Change and interval bounds are in percentage points. Change is later minus earlier.",
    "Valid wait answers only. Final weights represent rider trips.",
    sprintf("Independent waves, first-stage Taylor variance, 95%% t intervals with approximate degrees of freedom (R %s, survey %s).",
            getRversion(), packageVersion("survey")),
    "", paste0("| ", paste(headers, collapse = " | "), " |"), "| --- | ---: | ---: | ---: |",
    rows
  )
}
write_report(path, output)
away_from_zero <- sum(results[, 2L] > 0 | results[, 3L] < 0)
cat(sprintf("95%% intervals excluded zero in %d of %d wards.\nWrote %s.\n",
            away_from_zero, length(wards), path))
