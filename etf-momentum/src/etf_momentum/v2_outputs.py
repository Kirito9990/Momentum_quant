"""Shared CSV export for historical and independent virtual research."""

from pathlib import Path


def export_ledgers(run, output: Path) -> None:
    for name, book in run.books.items():
        stem = name.replace("/", "-").replace(" ", "_")
        book.daily.to_csv(output / f"{stem}-daily.csv", index_label="date")
        book.exposures.to_csv(output / f"{stem}-exposure.csv", index_label="date")
        run.episodes[name].to_csv(output / f"{stem}-episodes.csv", index=False)
        if not book.executions.empty:
            book.executions.to_csv(output / f"{stem}-portfolio-fills.csv", index=False)
        for sleeve, history in book.sleeves.items():
            sleeve_stem = sleeve.replace("/", "-").replace(" ", "_")
            history.to_csv(output / f"{stem}-{sleeve_stem}-sleeve.csv", index_label="date")
    for name, book in run.reversion.items():
        book.orders.to_csv(output / f"{name}-orders.csv", index=False)
    for name, core in (("momentum", run.momentum), ("momentum-no-daily-macro", run.no_macro)):
        core.risk_events.to_csv(output / f"{name}-risk.csv", index=False)
        core.schedule.join(core.targets).to_csv(output / f"{name}-monthly-targets.csv")
