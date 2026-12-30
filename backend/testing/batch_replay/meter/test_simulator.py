"""Read accounting on the fake's production-shaped call boundaries."""

from testing.pipeline_sim.store import CustomerData

from testing.batch_replay.meter.simulator import MeteredStore, SimulatorMeter


def test_counted_simulator_separates_misses_queries_and_authority():
    meter = SimulatorMeter()
    customer = CustomerData()
    store = MeteredStore(customer, namespace='demo', meter=meter)
    customer.add_user('synthetic')

    def attempt(tx):
        assert tx.get_existing('intakes', 'missing') is None
        assert not tx.get('intakes', 'missing')
        assert tx.first_pending('owner') is None
        tx.put('intakes', 'missing', {'ready': True})

    with meter.watch_documents(customer.client), meter.at('admission'):
        store.run(attempt)
        customer.client.collection('users').document('synthetic').get()

    counts = meter.report([])['stages']['admission']
    assert counts['reads'] == 2
    assert counts['writes'] == counts['queries'] == 1
    assert counts['callers']['authority/users']['reads'] == 1
    assert counts['callers']['get/intakes']['reads'] == 1
