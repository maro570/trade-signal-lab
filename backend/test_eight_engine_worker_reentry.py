"""The worker has to survive being called twice in one process.

Thread counts are process-wide and PyTorch refuses to change interop threads once parallel
work has begun, so configuring them inside run() made the worker single-use: a second call
raised "cannot set number of interop threads after parallel work has started". That is
invisible in production, which spawns a process per inference, and it is exactly what blocks
keeping an engine resident for an engine-major backtest.
"""
import eight_engine_worker as worker


class FakeTorch:
    def __init__(self, interop_raises=False):
        self.interop_raises = interop_raises
        self.calls = []

    def set_num_threads(self, value):
        self.calls.append(("num", value))

    def set_num_interop_threads(self, value):
        self.calls.append(("interop", value))
        if self.interop_raises:
            raise RuntimeError("cannot set number of interop threads after parallel work has started")


def _reset():
    worker._TORCH_THREADS_CONFIGURED = False


def test_the_counts_are_set_once_per_process():
    _reset()
    torch = FakeTorch()
    worker._configure_torch_threads(torch)
    worker._configure_torch_threads(torch)
    worker._configure_torch_threads(torch)
    assert torch.calls == [("num", 1), ("interop", 1)]


def test_a_process_that_already_started_parallel_work_still_runs():
    _reset()
    torch = FakeTorch(interop_raises=True)
    worker._configure_torch_threads(torch)          # must not raise
    assert torch.calls == [("num", 1), ("interop", 1)]
    assert worker._TORCH_THREADS_CONFIGURED is True


def test_run_no_longer_sets_the_counts_itself():
    """The guard only helps if run() goes through it, so this pins the call site."""
    import inspect
    source = inspect.getsource(worker.run)
    assert "_configure_torch_threads(torch)" in source
    assert "set_num_interop_threads" not in source
