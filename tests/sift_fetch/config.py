def test_weights_load_in_one_thread():
    # transformers' 4-thread weight loading can deadlock in safetensors (config.py); the worker
    # inherits the service's environment.
    import os

    import sift_fetch.config  # noqa: F401

    assert os.environ.get("HF_DEACTIVATE_ASYNC_LOAD")
