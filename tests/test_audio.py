import unittest
from unittest.mock import patch

from rdpflow import audio
from rdpflow.audio import parse_pactl_sources, parse_pipewire_dump


class PactlSourceTests(unittest.TestCase):
    def test_lists_sources_and_puts_default_first(self):
        payload = [
            {
                "name": "alsa_output.pci-0000_03_00.6.analog-stereo.monitor",
                "description": "Monitor of Built-in Audio",
                "properties": {"device.class": "monitor"},
            },
            {
                "name": "alsa_input.pci-0000_03_00.6.analog-stereo",
                "description": "Built-in Audio",
                "properties": {"device.class": "sound"},
            },
            {
                "name": "mic_denoise",
                "description": "Mic Denoise",
                "properties": {"device.class": "sound"},
            },
        ]
        devices = parse_pactl_sources(payload, "mic_denoise")
        self.assertEqual(
            [device.name for device in devices],
            ["mic_denoise", "alsa_input.pci-0000_03_00.6.analog-stereo"],
        )
        self.assertTrue(devices[0].is_default)
        self.assertEqual(devices[0].label, "Mic Denoise")

    def test_ignores_monitor_sources_even_without_property(self):
        payload = [
            {"name": "alsa_output.hdmi.monitor", "description": "Monitor of HDMI"},
            {"name": "usb_mic", "description": ""},
        ]
        devices = parse_pactl_sources(payload)
        self.assertEqual([device.name for device in devices], ["usb_mic"])
        self.assertEqual(devices[0].label, "usb_mic")

    def test_rejects_unexpected_payload(self):
        self.assertEqual(parse_pactl_sources("not json"), [])
        self.assertEqual(parse_pactl_sources([{"name": 3}]), [])


class PipeWireDumpTests(unittest.TestCase):
    def _dump(self):
        return [
            {
                "type": "PipeWire:Interface:Metadata",
                "props": {"metadata.name": "default"},
                "metadata": [
                    {
                        "subject": 0,
                        "key": "default.audio.source",
                        "value": {"name": "mic_denoise"},
                    }
                ],
            },
            {
                "type": "PipeWire:Interface:Node",
                "info": {
                    "props": {
                        "media.class": "Audio/Source",
                        "node.name": "alsa_input.pci-0000_03_00.6.analog-stereo",
                        "node.description": "Built-in Audio Analog Stereo",
                    }
                },
            },
            {
                "type": "PipeWire:Interface:Node",
                "info": {
                    "props": {
                        "media.class": "Audio/Source",
                        "node.name": "mic_denoise",
                        "node.description": "Mic Denoise",
                    }
                },
            },
            {
                "type": "PipeWire:Interface:Node",
                "info": {
                    "props": {
                        "media.class": "Stream/Input/Audio",
                        "node.name": "effect_input.rnnoise",
                    }
                },
            },
            {
                "type": "PipeWire:Interface:Node",
                "info": {
                    "props": {
                        "media.class": "Audio/Sink",
                        "node.name": "alsa_output.pci-0000_03_00.6.analog-stereo",
                    }
                },
            },
        ]

    def test_lists_audio_sources_with_default_marked(self):
        devices = parse_pipewire_dump(self._dump())
        self.assertEqual(
            [device.name for device in devices],
            ["mic_denoise", "alsa_input.pci-0000_03_00.6.analog-stereo"],
        )
        self.assertTrue(devices[0].is_default)
        self.assertFalse(devices[1].is_default)
        self.assertEqual(devices[1].label, "Built-in Audio Analog Stereo")

    def test_falls_back_to_configured_default(self):
        dump = self._dump()
        dump[0]["metadata"] = [
            {
                "subject": 0,
                "key": "default.configured.audio.source",
                "value": {"name": "alsa_input.pci-0000_03_00.6.analog-stereo"},
            }
        ]
        devices = parse_pipewire_dump(dump)
        self.assertTrue(devices[0].is_default)
        self.assertEqual(devices[0].name, "alsa_input.pci-0000_03_00.6.analog-stereo")

    def test_rejects_unexpected_payload(self):
        self.assertEqual(parse_pipewire_dump(None), [])


class ListAudioInputDevicesTests(unittest.TestCase):
    def test_uses_pactl_when_available(self):
        payload = [{"name": "mic_denoise", "description": "Mic Denoise"}]

        def which(name):
            return "/usr/bin/pactl" if name == "pactl" else None

        with (
            patch.object(audio.shutil, "which", which),
            patch.object(audio, "_run_json", return_value=payload),
            patch.object(audio, "_pactl_default_source", return_value="mic_denoise"),
        ):
            devices = audio.list_audio_input_devices()
        self.assertEqual([device.name for device in devices], ["mic_denoise"])
        self.assertTrue(devices[0].is_default)

    def test_falls_back_to_pipewire_when_pactl_is_missing(self):
        dump = [
            {
                "type": "PipeWire:Interface:Node",
                "info": {
                    "props": {
                        "media.class": "Audio/Source",
                        "node.name": "mic_denoise",
                        "node.description": "Mic Denoise",
                    }
                },
            }
        ]

        def which(name):
            return "/usr/bin/pw-dump" if name == "pw-dump" else None

        with (
            patch.object(audio.shutil, "which", which),
            patch.object(audio, "_pulse_socket_available", return_value=True),
            patch.object(audio, "_run_json", return_value=dump),
        ):
            devices = audio.list_audio_input_devices()
        self.assertEqual([device.name for device in devices], ["mic_denoise"])

    def test_pw_dump_is_not_used_without_pulse_server(self):
        def which(name):
            return "/usr/bin/pw-dump" if name == "pw-dump" else None

        with (
            patch.object(audio.shutil, "which", which),
            patch.object(audio, "_pulse_socket_available", return_value=False),
            patch.object(audio, "_run_json") as run_json,
        ):
            self.assertEqual(audio.list_audio_input_devices(), [])
        run_json.assert_not_called()


if __name__ == "__main__":
    unittest.main()
