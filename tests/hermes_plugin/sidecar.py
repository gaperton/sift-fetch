from hermes_plugin.sidecar import APPLE_SILICON, Settings


def test_plugin_auto_on_gpu_installs_mineru():
    settings = Settings(gpu=True, front_page_model="orange-small", pdf_engine="auto", idle_minutes=30)

    assert settings.mineru()
    assert settings.server_env()["PDF_ENGINE"] == "auto"
    assert settings.server_env()["PDF_MINERU_TIER"] == ("standard" if APPLE_SILICON else "basic")
    assert settings.server_env()["PDF_MINERU_VLM"] == ("mlx" if APPLE_SILICON else "auto")


def test_plugin_cpu_auto_keeps_the_small_install():
    settings = Settings(gpu=False, front_page_model="orange-small", pdf_engine="auto", idle_minutes=30)

    assert not settings.mineru()
    assert settings.server_env()["PDF_ENGINE"] == "inspector"
