"""Explicit hold/release confirmations and audit presentation, offline."""
from streamlit.testing.v1 import AppTest
from tests.test_paper_web import ui, APP
from tests.test_prospective_paper import confirm


def test_hold_requires_confirmation_and_release_is_explicit(ui):
    service, provider, _ = ui
    trade = confirm(service)
    app = AppTest.from_file(APP).run()
    app.button(key='nav:Paper Trading').click().run()
    def button(label):
        return next(b for b in app.button if b.label == label)
    button('Place on hold').click().run()
    assert not service.ledger.get(trade['trade_id'])['operational_hold']
    assert any('confirmation' in e.value for e in app.error)
    next(t for t in app.text_input if t.label == 'Hold reason').set_value('Review historical execution')
    next(c for c in app.checkbox if 'explicitly confirm' in c.label).check()
    button('Place on hold').click().run()
    assert not app.exception
    held = service.ledger.get(trade['trade_id'])
    assert held['operational_hold']['reason'] == 'Review historical execution'
    assert any(m.label == 'Held trades' and m.value == '1' for m in app.metric)
    assert any('Hold timestamp:' in m.value for m in app.markdown)
    assert any('Held reserved capital:' in m.value for m in app.markdown)
    assert any('Hold audit history' in m.value for m in app.markdown)
    button('Release hold').click().run()
    assert service.ledger.get(trade['trade_id']) == held
    next(t for t in app.text_input if t.label == 'Release reason').set_value('Resume gated monitoring')
    next(c for c in app.checkbox if 'explicitly confirm' in c.label).check()
    button('Release hold').click().run()
    assert not app.exception
    assert not service.ledger.get(trade['trade_id'])['operational_hold']
    assert not provider.calls
    assert len(service.ledger.hold_history(trade['trade_id'])) == 2


def test_stale_displayed_confirmation_does_not_authorize_new_revision(ui):
    from autot.paper_trade.service import STATE_FIELDS
    service, _, _ = ui
    trade = confirm(service)
    app = AppTest.from_file(APP).run()
    app.button(key='nav:Paper Trading').click().run()
    next(t for t in app.text_input if t.label == 'Hold reason').set_value('Reviewed old revision')
    next(c for c in app.checkbox if 'explicitly confirm' in c.label).check()
    changed = service.ledger.update(trade, dict(
        {k: trade.get(k) for k in STATE_FIELDS}, review_required=True, review_reason='New evidence'))
    next(b for b in app.button if b.label == 'Place on hold').click().run()
    assert not app.exception
    assert service.ledger.get(trade['trade_id']) == changed
    assert not service.ledger.hold_history(trade['trade_id'])
    assert not next(c for c in app.checkbox if 'explicitly confirm' in c.label).value
