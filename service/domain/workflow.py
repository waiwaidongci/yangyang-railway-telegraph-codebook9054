"""Expose publication, integrity checking, and contextual reading-room actions."""
from . import intake, locator, lottery, projection, semantics, verify


def configure(db):
    intake.setup(db)
    projection.setup(db)
    verify.setup(db)
    locator.setup(db)
    lottery.setup(db)


ACTIONS = {
    'stage-telegraph-circular': intake.stage,
    'publish-telegraph-index': projection.project,
    'resolve-telegraph-origin': locator.search,
    'check-code-epoch-coverage': verify.run,
    'record-telegram-lookup': locator.keep,
    'show-office-epochs': semantics.office_coverage,
    'list-retired-offices': semantics.find_retired_offices,
    'source-rejections': intake.rejection_report,
    'read-source-line': intake.line_at,
    'delivery-manifest': intake.manifest,
    'restore-publication': projection.restore,
    'publication-omissions': projection.omissions,
    'source-history': projection.timeline,
    'publication-coverage': projection.coverage_by_edition,
    'browse-source-scope': locator.browse,
    'read-reading-trace': locator.trace_details,
    'replay-reading-trace': locator.replay,
    'review-reading-trace': locator.review,
    'compare-lookup-window': locator.lookup_window,
    'open-reading-traces': locator.open_traces,
    'read-integrity-report': verify.inspect,
    'compare-integrity-reports': verify.compare,
    'list-integrity-reports': verify.listings,
    'open-repair-case': verify.open_case,
    'resolve-repair-case': verify.finish_case,
    'track-recurring-findings': verify.recurring_issues,
    # Tag-cylinder lottery audit for restored codebook editions.
    'configure-lottery-cylinder': lottery.configure,
    'draw-lottery-tag': lottery.draw,
    'submit-lottery-verification': lottery.verify,
    'read-lottery-cylinder': lottery.read,
    'list-lottery-cylinders': lottery.list_cylinders,
    'list-misprint-originals': lottery.list_flags,
    # Aliases using the codebook/cylinder vocabulary of the operating brief.
    'configure-codebook-cylinder': lottery.configure,
    'configure-tag-cylinder': lottery.configure,
    'build-lottery-cylinder': lottery.configure,
    'prepare-codebook-cylinder': lottery.configure,
    'open-codebook-cylinder': lottery.draw,
    'open-lottery-cylinder': lottery.draw,
    'draw-codebook-tag': lottery.draw,
    'draw-cylinder-tag': lottery.draw,
    'record-codebook-verification': lottery.verify,
    'record-lottery-verification': lottery.verify,
    'submit-codebook-verification': lottery.verify,
    'verify-lottery-tag': lottery.verify,
    'read-codebook-cylinder': lottery.read,
    'read-tag-cylinder': lottery.read,
    'get-lottery-cylinder': lottery.read,
    'cylinder-detail': lottery.read,
}

REPLAY_ACTIONS = set()
