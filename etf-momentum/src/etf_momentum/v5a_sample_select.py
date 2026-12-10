"""Index One calculation steps for the registered historical security sample."""

def execute(operation, context):
    inputs = operation["input"]
    reference = inputs["registry"]["output"]
    closes = inputs["cap"]["output"]
    day = operation["parameters"]["audit_date"]
    joined = reference.join(closes, on="id", how="left")
    listed = (
        pl.col("listed_at").is_not_null()
        & (pl.col("listed_at").cast(pl.String).str.slice(0, 10) <= day)
        & (pl.col("delisted_at").is_null() | (pl.col("delisted_at").cast(pl.String).str.slice(0, 10) >= day))
    )
    sized = (
        pl.col("figi_share_class").is_not_null()
        & (pl.col("date").cast(pl.String).str.slice(0, 10) == day)
        & pl.col("marketCap").is_finite()
        & (pl.col("marketCap") > 0)
    )
    qualified = joined.filter(listed & sized).sort(
        ["marketCap", "id"], descending=[True, False]
    )
    shortlist = qualified.unique(subset=["figi_share_class"], keep="first", maintain_order=True)
    return shortlist.head(600).with_columns(
        pl.lit(reference.height).alias("registry_rows"),
        pl.lit(joined.filter(listed).height).alias("listed_rows"),
        pl.lit(qualified.height).alias("same_date_cap_rows"),
        pl.lit(qualified.height - shortlist.height).alias("duplicate_listings_removed"),
    )
