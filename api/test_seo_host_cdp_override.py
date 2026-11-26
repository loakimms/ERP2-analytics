import unittest
from unittest.mock import patch


class SeoHostCdpOverrideTest(unittest.TestCase):
    def test_remote_pc_cdp_is_kept(self) -> None:
        import main

        with (
            patch("main._use_host_chrome", return_value=True),
            patch("main._host_cdp_override_url_from_request", return_value="http://192.168.0.52:9223"),
            patch("main._probe_cdp_json_version_sync") as probe,
        ):
            self.assertEqual(main._seo_host_cdp_override_url(None), "http://192.168.0.52:9223")
            probe.assert_not_called()

    def test_local_host_chrome_is_targeted_when_open(self) -> None:
        """로컬 화면에서는 접속 PC CDP가 없으므로, 열려 있는 기본 Host Chrome으로 다시 붙어야 한다."""
        import main

        with (
            patch("main._use_host_chrome", return_value=True),
            patch("main._host_cdp_override_url_from_request", return_value=None),
            patch("main._pw_cdp_url", return_value="http://192.168.65.254:9223"),
            patch("main._probe_cdp_json_version_sync", return_value=True) as probe,
        ):
            self.assertEqual(main._seo_host_cdp_override_url(None), "http://192.168.65.254:9223")
            probe.assert_called_once()
            self.assertEqual(probe.call_args.kwargs.get("host"), "192.168.65.254")
            self.assertEqual(probe.call_args.kwargs.get("port"), 9223)

    def test_no_target_when_host_chrome_closed(self) -> None:
        import main

        with (
            patch("main._use_host_chrome", return_value=True),
            patch("main._host_cdp_override_url_from_request", return_value=None),
            patch("main._pw_cdp_url", return_value="http://192.168.65.254:9223"),
            patch("main._probe_cdp_json_version_sync", return_value=False),
        ):
            self.assertIsNone(main._seo_host_cdp_override_url(None))

    def test_no_target_when_host_chrome_mode_off(self) -> None:
        import main

        with (
            patch("main._use_host_chrome", return_value=False),
            patch("main._host_cdp_override_url_from_request", return_value=None),
            patch("main._probe_cdp_json_version_sync") as probe,
        ):
            self.assertIsNone(main._seo_host_cdp_override_url(None))
            probe.assert_not_called()

    def test_seo_endpoints_use_seo_override(self) -> None:
        import inspect
        import main

        for fn in (main.seo_hashtag_audit, main.seo_title_optimizer):
            src = inspect.getsource(fn)
            self.assertIn("_seo_host_cdp_override_url(request", src, msg=fn.__name__)


if __name__ == "__main__":
    unittest.main()
