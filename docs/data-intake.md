# Reading a customer's file

Uploads and connectors go through the same profiler, which works out what each
column *is* before anything is forecast from it.

**The file opens first.** The delimiter is sniffed rather than assumed — a
semicolon CSV is what Excel writes anywhere the comma is the decimal separator,
and reading it as a comma file yields one column holding the whole line. Tabs
and pipes work the same way, and a delimiter inside a quoted value is not
counted as one. Encoding is detected across UTF-8, UTF-8 with a byte order
mark, cp1252 and latin-1, so `région` stays `région`. A report title and a
blank line above the header are skipped, and blank trailing rows are dropped.
A row holding more values than the header has columns is refused rather than
truncated, because truncation drops whatever sat past the last column and does
it in silence. A workbook is opened at the sheet that holds the data rather
than at whichever one comes first, and a label merged down a block of rows is
carried down the rows it spans instead of arriving once with nulls beneath it.

**Values are read, not assumed.** Money arrives from Excel as `$1,234.56`, from
a German ERP as `1.234,56`, from a French one as `1 234,56`, from an Indian
ledger as `₹1,00,000`, from an accounting package as `(890.00)`, from a
mainframe as `1000-`, and with a unit stuck on the end as `1000 kg`. All of
those are numbers, and all of them are read as numbers — by one reader, which
works out what the separators mean before removing them. Stripping the commas
as decoration first is how `1.234,56` becomes 1.23456, and a target a
thousandfold small is a file that looks like it imported cleanly.

Dates arrive as ISO, as `15.01.2024`, as an ISO timestamp with or without
milliseconds and with or without a zone, as `20240115`, as `2024Q1`, as
`2024-W03`, as `FY24-P01`, and as the Excel serial `45292` that a spreadsheet
leaves behind when it loses its formatting. A convention is chosen from a
sample, applied to the whole column, and kept only if it explains nearly every
row — so one stray token cannot drag a column into the wrong reading.

The values that come out are what gets stored. Everything downstream reads the
Parquet through DuckDB's `TRY_CAST`, and `"$1,234.56"` casts to `NULL`, so a
column detected but not converted would be a column silently full of nothing.
The original upload is kept untouched alongside it.

**Day/month order is the one guess worth arguing about.** `01/02/2024` is the
first of February in most of the world and the second of January in the United
States. Where a value passes the twelfth the data settles it outright. Where a
monthly file holds its day-of-month fixed, the position that never moves is the
day — which is how `01/01, 02/01, 03/01` stays January, February, March instead
of collapsing into the first three days of January. Where every value genuinely
fits both readings, no algorithm can do better than guess, so the profile says
so and `date_order` on the upload settles it by hand.

How each column was read is recorded and shown beside it, because a date read
in the wrong order is the one mistake nothing downstream can catch. A value
that was present and could not be read counts as missing and is reported as
such — a blank cell and an unreadable one are different problems, and only one
of them is about the data.

A fiscal period label means the company's own year, not January's:
`FISCAL_YEAR_START_MONTH` moves `FY24-P01` to October for a US federal
calendar or April for an Indian one. And the calendar step is inferred from
whether the gaps actually agree on one — five readings a day apart and one a
year later have a median gap of one day, and calling that daily asks for four
hundred periods holding six observations.

**Two table shapes are recognised as shapes.** A planning sheet writes its
periods across the top — `Jan 2024`, `Feb 2024`, … — and those headings are
data, so the table is turned on its side before anything is read from it. Long
format is the opposite trap: `date, metric, value` profiles perfectly well, and
means nothing when summed, because the number is revenue on one row and units
on the next. Where the values under a category are orders of magnitude apart
the profile says so, because nothing downstream can tell — by then it is a
column of doubles like any other.

**Roles come from meaning, not position.** `revenue`, `rev`, `umsatz`,
`ventas`, `chiffre_affaires`, `totalRevenue`, `fct_order__net_rev_usd` and
`Net Revenue` all name the same thing, and reordering the columns does not
change which one is the target. A word that names the measure beats one that
only says it is a sum, so `order_revenue` wins over `line_total`. A column with
more distinct values than a category plausibly has is treated as an identifier:
it stays available to group by, but is not offered by default, because
grouping by `customer_id` asks for a forecast per customer and pools almost all
of them into "Others".
