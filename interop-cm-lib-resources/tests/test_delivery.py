"""AssembledDelivery: an Assembler's clock, seeding and emits, run for one consumer.

Most tests drive time by hand: a fake clock for the assembler and a fake ``later`` that records the timer instead of
starting one, so a test fires it when it chooses. The last two run on gevent's own timers.
"""
import pytest

from icm.resources import Assembler, AssembledDelivery, DeliveryPolicy, ResourceData

from test_definitions_and_assembler import ALIAS, FakeVIP


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeLater:
    """``later(seconds, function)`` that keeps the timers; ``fire()`` runs the earliest live one."""

    class Handle:
        def __init__(self, seconds, function):
            self.seconds, self.function, self.cancelled = seconds, function, False

        def cancel(self):
            self.cancelled = True

    def __init__(self):
        self.timers = []

    def __call__(self, seconds, function):
        handle = self.Handle(seconds, function)
        self.timers.append(handle)
        return handle

    @property
    def live(self):
        return [t for t in self.timers if not t.cancelled]

    def fire(self):
        timer = self.live[0]
        timer.cancelled = True
        timer.function()


class FakeSeeder:
    def __init__(self):
        self.asked = []

    def request(self, fields):
        self.asked.append(frozenset(fields))


def _delivery(policy, required, **kwargs):
    clock, later, out = Clock(), FakeLater(), []
    assembler = Assembler(policy, required, clock=clock)
    delivery = AssembledDelivery(assembler, lambda emit, **ctx: out.append((emit, ctx)) or len(out), later=later, **kwargs)
    return delivery, clock, later, out


def test_every_complete_window_times_out_at_its_own_max_wait():
    delivery, clock, later, out = _delivery(DeliveryPolicy(kind='complete', max_wait=5), {'W', 'V'})
    for window in range(3):                              # V never arrives: each window ends by max_wait
        delivery.offer({'W': window}, topic=f't{window}')
        assert [t.seconds for t in later.live] == [5.0]  # one timer, at this window's deadline
        clock.t += 5
        later.fire()
        assert not later.live                            # nothing due until the next arrival
    assert [(e.reason, e.values['W'], ctx['topic']) for e, ctx in out] == [('max_wait', 0, 't0'), ('max_wait', 1, 't1'),
                                                                           ('max_wait', 2, 't2')]


def test_an_arrival_that_completes_the_window_cancels_its_timer():
    delivery, clock, later, out = _delivery(DeliveryPolicy(kind='complete', max_wait=5), {'W', 'V'})
    delivery.offer({'W': 1})
    first = later.live[0]
    clock.t += 2
    assert delivery.offer({'V': 230}) == 1               # offer returns what deliver returned
    assert first.cancelled and not later.live and out[0][0].reason == 'complete'


def test_interval_runs_from_start_and_follows_each_emit():
    delivery, clock, later, out = _delivery(DeliveryPolicy(kind='interval', interval=10), {'W'})
    delivery.start()
    assert [t.seconds for t in later.live] == [10.0]
    delivery.offer({'W': 1})                             # an arrival only feeds the state; the deadline stays
    assert [t.seconds for t in later.live] == [10.0]
    clock.t += 10
    later.fire()
    assert out[-1][0].reason == 'interval' and out[-1][0].values == {'W': 1}
    assert [t.seconds for t in later.live] == [10.0]     # the next interval, from this emit


def test_a_late_timer_with_nothing_due_waits_a_little_rather_than_spinning():
    delivery, clock, later, out = _delivery(DeliveryPolicy(kind='interval', interval=10), {'W'})
    delivery.start()
    later.fire()                                          # fired early: the clock has not moved, nothing is due
    assert not out and later.live[0].seconds >= AssembledDelivery.IDLE_RETRY


def test_stop_cancels_the_timer_and_ignores_what_comes_later():
    delivery, clock, later, out = _delivery(DeliveryPolicy(kind='complete', max_wait=5), {'W', 'V'})
    delivery.offer({'W': 1})
    timer = later.live[0]
    delivery.stop()
    assert timer.cancelled and not delivery.armed
    assert delivery.offer({'W': 2, 'V': 3}) is None and not out
    timer.function()                                      # a timer that fires anyway does nothing
    assert not out


def test_widen_adds_required_and_context_fields():
    delivery, clock, later, out = _delivery(DeliveryPolicy(kind='complete'), {'W'})
    delivery.widen(required={'W', 'W_SF'}, context={'W_SF'})
    assert delivery.assembler.required == {'W', 'W_SF'} and delivery.assembler.context == {'W_SF'}
    assert delivery.offer({'W': 5}) is not None          # W_SF is context: complete does not wait for it


def test_missing_fields_are_asked_of_the_seeder_after_arrivals_and_clock_emits():
    seeder = FakeSeeder()
    delivery, clock, later, out = _delivery(DeliveryPolicy(kind='complete', max_wait=5), {'W', 'V'}, seeder=seeder)
    delivery.offer({'W': 1})
    assert seeder.asked == [{'V'}]
    clock.t += 5
    later.fire()
    assert seeder.asked == [{'V'}, {'V'}]


def test_a_delivery_that_fails_on_the_clock_does_not_stop_it():
    clock, later = Clock(), FakeLater()

    def deliver(emit, **ctx):
        raise RuntimeError('target unreachable')
    delivery = AssembledDelivery(Assembler(DeliveryPolicy(kind='interval', interval=10), {'W'}, clock=clock), deliver,
                                 later=later)
    delivery.start()
    clock.t += 10
    later.fire()
    assert [t.seconds for t in later.live] == [10.0]


def test_the_clock_holds_the_given_lock():
    held = []

    class Lock:
        def __enter__(self):
            held.append(True)

        def __exit__(self, *exc):
            held.append(False)
    delivery, clock, later, out = _delivery(DeliveryPolicy(kind='interval', interval=10), {'W'}, lock=Lock())
    delivery.start()
    clock.t += 10
    later.fire()
    assert held == [True, False] and out


def test_resource_data_times_out_every_complete_window():
    gevent = pytest.importorskip('gevent')
    agent = FakeVIP(); out = []
    rd = ResourceData.from_definition(agent, 'site/pv/openfmb', ALIAS)
    rd.subscribe(lambda *args: out.append(args[-2]), DeliveryPolicy(kind='complete', max_wait=0.1), driver=None)
    for window in range(3):                              # Hz never arrives
        agent.publish('devices/site/pv/all', [{'W': 1000 * (window + 1), 'V': 230}, {}])
        gevent.sleep(0.25)
    rd.unsubscribe()
    assert [h[ResourceData.ASSEMBLY_HEADER]['reason'] for h in out] == ['max_wait'] * 3


def test_gevent_timers_fire_and_stop():
    gevent = pytest.importorskip('gevent')
    out = []
    delivery = AssembledDelivery(Assembler(DeliveryPolicy(kind='interval', interval=0.1), {'W'}),
                                 lambda emit, **ctx: out.append(emit))
    delivery.start()
    delivery.offer({'W': 1})
    gevent.sleep(0.35)
    delivery.stop()
    n = len(out)
    assert n >= 2 and all(e.reason == 'interval' for e in out)
    gevent.sleep(0.25)
    assert len(out) == n and not delivery.armed
