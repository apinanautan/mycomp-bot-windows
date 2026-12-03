import os
import queue
import subprocess
import unittest
from unittest.mock import MagicMock, PropertyMock, patch


@unittest.skipUnless(os.name == "nt", "Windows host only")
class WindowsHostTests(unittest.TestCase):
    def setUp(self):
        from windows import MyCompBot as app
        for name, value in {"TAILSCALE_HOST": "example.test.ts.net", "TAILSCALE_HTTPS_PORT": 443,
                            "TAILSCALE_PATH": "/mycomp", "TAILSCALE_PUBLIC_HEALTH": "https://example.test.ts.net/mycomp/health"}.items():
            patcher = patch.object(app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_tray_tooltip_cannot_stop_shortcut_polling(self):
        from windows import MyCompBot as app

        for tray_error in (None, OSError("notification area unavailable")):
            with self.subTest(tray_error=tray_error):
                instance = MagicMock()
                instance._closing = False
                instance.process = instance.remote_commander_process = None
                instance.tunnel_queue = queue.Queue()
                instance.tailscale_discovery_queue = queue.Queue()
                instance.tailscale_queue = queue.Queue()
                detail = "⚠️" * 200
                instance.tailscale_queue.put((False, False, detail))
                title = PropertyMock(side_effect=tray_error)
                with patch.object(type(instance.tray_icon), "title", title, create=True), \
                     patch.object(app, "SHOW_WINDOW_REQUEST") as request, \
                     patch.object(app, "COMMANDS"), \
                     patch.object(app.urllib.request, "urlopen", side_effect=OSError):
                    request.exists.side_effect = [False, True]
                    if tray_error:
                        with self.assertLogs(app.__name__, level="ERROR"):
                            app.MyCompBot._poll(instance)
                    else:
                        app.MyCompBot._poll(instance)
                    instance.after.assert_called_once_with(200, instance._poll)
                    app.MyCompBot._poll(instance)
                    request.unlink.assert_called_once_with(missing_ok=True)
                    instance._show_from_tray.assert_called_once()
                title.assert_called_once_with("MyComp Bot - Tailscale check failed")
                instance.tailscale_status.set.assert_called_once_with("Public connection FAILED: " + detail)

    def test_bridge_actions_are_routed_to_uia_automation(self):
        """Every action the windows_ui capability forwards to the bridge must be
        dispatched by _execute_ui; otherwise the app answers
        'unsupported Windows desktop action' and the feature is unreachable
        from MCP even though the bridge implements it."""
        from windows import MyCompBot as app
        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.automation = MagicMock()
        instance.automation.execute.return_value = {"ok": True}
        for action in ("wait_until", "batch", "observe", "list_windows", "find_element",
                       "set_value", "close_window", "minimize_window", "set_window_frame",
                       "inspect_elements", "observe_summary", "observe_changes"):
            with self.subTest(action=action):
                instance._execute_ui({"action": action, "name_contains": "x", "steps": []})
                self.assertTrue(instance.automation.execute.called, action)
                instance.automation.reset_mock()

    def test_capture_window_uses_selected_uia_bounds_without_input(self):
        from windows import MyCompBot as app
        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.automation = MagicMock()
        instance.capture = MagicMock()
        instance.automation.execute.return_value = {"windows": [{"handle": 123, "bounds": {"x": 12, "y": 34, "width": 640, "height": 480}}]}
        instance.capture.capture.return_value = {"path": "capture.png", "bounds": {"x": 12, "y": 34, "width": 640, "height": 480}}
        result = instance._execute_ui({"action": "capture_window", "handle": 123})
        instance.capture.capture.assert_called_once_with({"x": 12, "y": 34, "width": 640, "height": 480}, format="jpeg", quality=80, scale=1.0)
        self.assertEqual(result["window"]["handle"], 123)
        with self.assertRaises(ValueError):
            instance._execute_ui({"action": "capture_window"})
    def test_funnel_endpoint_uses_this_installation_domain_port_and_path(self):
        from windows import MyCompBot as app
        app._configure_tailscale_endpoint("https://another.tailnet.ts.net:8443/bot")
        self.assertEqual(app.TAILSCALE_HOST, "another.tailnet.ts.net")
        self.assertEqual(app.TAILSCALE_HTTPS_PORT, 8443)
        self.assertEqual(app.TAILSCALE_PATH, "/bot")
        self.assertEqual(app.TAILSCALE_PUBLIC_HEALTH, "https://another.tailnet.ts.net:8443/bot/health")

    def test_stop_terminates_only_owned_engine_process_tree(self):
        from windows import MyCompBot as app
        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.process = MagicMock(pid=1234)
        instance.process.poll.return_value = None
        instance.status = MagicMock()
        with patch.object(app.subprocess, "run") as run:
            instance._stop()
        self.assertEqual(run.call_args.args[0], ["taskkill.exe", "/PID", "1234", "/T", "/F"])

    def test_update_handoff_uses_base_python_and_quits_only_after_launch(self):
        from windows import MyCompBot as app
        import queue
        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.update_queue = queue.Queue()
        instance.update_queue.put(("ready", app.Path("C:/staged/source")))
        instance._quit = MagicMock()
        with patch.object(app.shutil, "copy2"), patch.object(app.subprocess, "Popen") as launch:
            instance._process_update_events()
        arguments = launch.call_args.args[0]
        self.assertEqual(arguments[0], str(getattr(app.sys, "_base_executable", app.sys.executable)))
        self.assertIn("--parent-pid", arguments)
        self.assertIn("C:\\staged\\source", arguments)
        instance._quit.assert_called_once()

    def test_autostart_registry_value_uses_current_pythonw_and_host(self):
        from windows import MyCompBot as app

        command = subprocess.list2cmdline([
            str(app.ROOT / ".venv" / "Scripts" / "pythonw.exe"),
            str(app.Path(app.__file__).resolve()),
        ])
        fake = MagicMock(HKEY_CURRENT_USER=object(), REG_SZ=1)
        key = fake.CreateKey.return_value.__enter__.return_value
        with patch.object(app, "winreg", fake):
            app._set_autostart(True)
            fake.SetValueEx.assert_called_once_with(key, app.AUTOSTART_NAME, 0, 1, command)
            app._set_autostart(False)
            fake.DeleteValue.assert_called_once_with(key, app.AUTOSTART_NAME)

    def test_funnel_route_check_uses_only_mycomp_path(self):
        from windows import MyCompBot as app

        status = {
            "Web": {
                f"{app.TAILSCALE_HOST}:443": {
                    "Handlers": {
                        "/": {"Proxy": "http://127.0.0.1:8765"},
                        "/mycomp": {"Proxy": "http://127.0.0.1:8645"},
                    }
                }
            }
        }
        self.assertTrue(app._funnel_route_is_mycomp(status))
        status["Web"][f"{app.TAILSCALE_HOST}:443"]["Handlers"]["/mycomp"]["Proxy"] = "http://127.0.0.1:9999"
        self.assertFalse(app._funnel_route_is_mycomp(status))

    def test_funnel_repair_turns_off_only_mapped_path(self):
        from windows import MyCompBot as app

        with patch.object(app, "_tailscale_command", return_value="tailscale.exe"), patch.object(
            app.subprocess, "run", side_effect=[MagicMock(returncode=0), MagicMock(returncode=0)]
        ) as run:
            app._repair_mycomp_funnel()

        off, on = [call.args[0] for call in run.call_args_list]
        self.assertEqual(off[1:], ["funnel", "--https=443", "--set-path=/mycomp", "off"])
        self.assertIn("--set-path=/mycomp", on)
        self.assertIn("http://127.0.0.1:8645/", on)
        self.assertIn("--bg", on)
        self.assertNotIn("reset", off + on)
        self.assertNotIn("down", off + on)

    def test_autofix_toggle_persists_enabled_state(self):
        from windows import MyCompBot as app

        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.tailscale_autofix = True
        instance.tray_icon = None
        instance.next_tailscale_check = 0
        values = {"OTHER_SETTING": "preserved"}
        with patch.object(app, "_read_env", return_value=values.copy()), patch.object(app, "_write_env") as write:
            instance._toggle_tailscale_autofix()
            self.assertFalse(instance.tailscale_autofix)
            self.assertEqual(write.call_args.args[0]["MYCOMP_TAILSCALE_AUTOFIX"], "false")
            self.assertEqual(write.call_args.args[0]["OTHER_SETTING"], "preserved")
            instance._toggle_tailscale_autofix()
            self.assertTrue(instance.tailscale_autofix)
            self.assertEqual(write.call_args.args[0]["MYCOMP_TAILSCALE_AUTOFIX"], "true")

    def test_public_funnel_probe_requires_every_advertised_address(self):
        from windows import MyCompBot as app
        healthy = MagicMock(returncode=0, stdout='{"status":"ok","service":"mycomp-bot"}', stderr="")
        failed = MagicMock(returncode=35, stdout="", stderr="TLS handshake failed")
        with patch.object(app, "_public_funnel_ips", return_value=["203.0.113.1", "203.0.113.2"]), \
             patch.object(app.subprocess, "run", side_effect=[healthy, failed]) as run:
            with self.assertRaisesRegex(RuntimeError, "203.0.113.2: TLS handshake failed"):
                app._probe_public_funnel()
        self.assertEqual(run.call_count, 2)

    def test_public_tls_failure_rebinds_after_route_repair_and_obeys_cooldown(self):
        from windows import MyCompBot as app
        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.tailscale_queue = queue.Queue()
        instance.tailscale_public_failures = 1
        instance.next_tailscale_rebind = 0
        response = MagicMock(status=200)
        response.__enter__.return_value = response
        result = MagicMock(returncode=0, stdout='{}')
        with patch.object(app.urllib.request, 'urlopen', return_value=response), \
             patch.object(app.json, 'load', return_value={'status': 'ok'}), \
             patch.object(app, '_funnel_route_is_mycomp', return_value=True), \
             patch.object(app, '_repair_mycomp_funnel') as repair, \
             patch.object(app, '_probe_public_funnel', side_effect=[RuntimeError('TLS'), RuntimeError('TLS'), '203.0.113.1']) as probe, \
             patch.object(app.subprocess, 'run', return_value=result) as run, \
             patch.object(app.time, 'sleep'), patch.object(app.time, 'monotonic', return_value=100):
            instance._check_tailscale(manual=False)
            self.assertTrue(instance.tailscale_queue.get_nowait()[1])
            repair.assert_called_once()
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(sum(command[1:] == ['debug', 'rebind'] for command in commands), 1)
            self.assertEqual(instance.next_tailscale_rebind, 400)
            probe.side_effect = [RuntimeError('TLS'), RuntimeError('TLS')]
            instance._check_tailscale(manual=True)
            _, ok, detail = instance.tailscale_queue.get_nowait()
            self.assertFalse(ok)
            self.assertIn('cooling down', detail)
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(sum(command[1:] == ['debug', 'rebind'] for command in commands), 1)
            self.assertFalse(any('reset' in command or 'down' in command for command in commands))
    def test_remote_commander_autostart_toggle_persists_without_overwriting_settings(self):
        from windows import MyCompBot as app

        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.remote_commander_autostart = MagicMock()
        instance.remote_commander_autostart.get.return_value = False
        instance.remote_commander_autostart_enabled = True
        instance.tray_icon = None
        values = {"OTHER_SETTING": "preserved"}
        with patch.object(app, "_read_env", return_value=values.copy()), patch.object(app, "_write_env") as write:
            instance._toggle_remote_commander_autostart()

        self.assertFalse(instance.remote_commander_autostart_enabled)
        self.assertEqual(write.call_args.args[0]["MYCOMP_REMOTE_DESKTOP_COMMANDER_AUTOSTART"], "false")
        self.assertEqual(write.call_args.args[0]["OTHER_SETTING"], "preserved")

    def test_remote_commander_start_reuses_existing_agent(self):
        from windows import MyCompBot as app

        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.remote_commander_process = None
        instance.remote_commander_log = None
        instance.remote_commander_status = MagicMock()
        instance.remote_commander_pid = None
        with patch.object(app, "_remote_commander_pid", return_value=12744), patch.object(app.subprocess, "Popen") as popen:
            instance._start_remote_commander()

        self.assertEqual(instance.remote_commander_pid, 12744)
        instance.remote_commander_status.set.assert_called_once_with("Already running (PID 12744)")
        popen.assert_not_called()

    def test_remote_commander_start_uses_requested_npx_command(self):
        from windows import MyCompBot as app

        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.remote_commander_process = None
        instance.remote_commander_log = None
        instance.remote_commander_status = MagicMock()
        instance.remote_commander_pid = None
        fake_log = MagicMock()
        fake_process = MagicMock(pid=24680)
        with patch.object(app, "_remote_commander_pid", return_value=None), patch.object(app.shutil, "which", return_value=r"C:\Program Files\nodejs\npx.cmd"), patch.object(app, "APP_DATA") as app_data, patch.object(app.subprocess, "Popen", return_value=fake_process) as popen:
            app_data.mkdir = MagicMock()
            app_data.__truediv__.return_value.open.return_value = fake_log
            instance._start_remote_commander()

        command = popen.call_args.args[0]
        self.assertIn("-y", command)
        self.assertIn("@wonderwhy-er/desktop-commander@latest", command)
        self.assertTrue(command.endswith(" remote"))
        self.assertEqual(instance.remote_commander_process, fake_process)
        self.assertEqual(instance.remote_commander_pid, 24680)


    def test_autofix_watchdog_works_without_tk_poll(self):
        from windows import MyCompBot as app
        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.tailscale_autofix = True
        instance.tailscale_busy = False
        instance._tailscale_watchdog_stop = MagicMock()
        instance._tailscale_watchdog_stop.is_set.side_effect = [False, True]
        instance._run_tailscale_check = MagicMock()
        with patch.object(app, "_read_env", return_value={"MYCOMP_PUBLIC_BASE_URL": "https://example.test.ts.net/mycomp"}), patch.object(app, "_configure_tailscale_endpoint"):
            instance._autofix_watchdog_loop()
        instance._run_tailscale_check.assert_called_once_with(manual=False)
        self.assertFalse(instance.tailscale_busy)
        instance._tailscale_watchdog_stop.wait.assert_called_once_with(app.TAILSCALE_AUTOFIX_INTERVAL)

    def test_autofix_busy_flag_recovers_after_check_exception(self):
        from windows import MyCompBot as app
        instance = app.MyCompBot.__new__(app.MyCompBot)
        instance.tailscale_busy = True
        instance._check_tailscale = MagicMock(side_effect=RuntimeError("temporary failure"))
        with self.assertRaisesRegex(RuntimeError, "temporary failure"):
            instance._run_tailscale_check(manual=False)
        self.assertFalse(instance.tailscale_busy)


if __name__ == "__main__":
    unittest.main()
