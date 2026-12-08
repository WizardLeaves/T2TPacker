import gzip
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import yaml

from t2tpacker.__main__ import interactive_config
from t2tpacker.codecs import CodecRegistry
from t2tpacker.config import load_config, load_connections, parse_yaml, save_algorithms, save_config
from t2tpacker.packet import (
    BINARY,
    HEADER,
    MAGIC,
    MAX_MESSAGE_SIZE,
    NAMED_VERSION,
    TEXT,
    VERSION,
    Algorithm,
    decode_message,
    encode_message,
    packet_sizes,
)


PROJECT = Path(__file__).resolve().parents[1]
ALGORITHMS_TEMPLATE = PROJECT / "algorithms.example.yaml"
PLUGIN_NAME = "example.zlib.v1"


class PacketTests(unittest.TestCase):
    def setUp(self):
        self.registry = load_config(PROJECT / "config.example.yaml", ALGORITHMS_TEMPLATE).build_registry()
        self.plugin = self.registry.by_name(PLUGIN_NAME)

    def test_builtins_keep_v1_wire_format(self):
        message = "温度 23℃"
        raw = message.encode("utf-8")
        payloads = (
            (Algorithm.NONE, raw),
            (Algorithm.GZIP, gzip.compress(raw, compresslevel=3, mtime=0)),
        )
        registry = CodecRegistry(gzip_level=3)
        for algorithm, payload in payloads:
            with self.subTest(algorithm=algorithm):
                v1 = HEADER.pack(MAGIC, VERSION, algorithm, TEXT, len(raw)) + payload
                self.assertEqual(encode_message(message, algorithm, 3), v1)
                self.assertEqual(encode_message(message, registry.by_legacy_id(algorithm)), v1)
                self.assertEqual(decode_message(v1), message)
                self.assertEqual(decode_message(v1, registry=self.registry), message)

    def test_plugin_preserves_message_type_and_payload(self):
        for source in ("", b"", "采集 🌡️", bytes(range(256)), b"x" * MAX_MESSAGE_SIZE):
            with self.subTest(source_type=type(source), size=len(source)):
                packet = encode_message(source, self.plugin)
                raw = source.encode("utf-8") if isinstance(source, str) else source
                kind = TEXT if isinstance(source, str) else BINARY
                name = PLUGIN_NAME.encode("ascii")
                header = HEADER.pack(MAGIC, NAMED_VERSION, len(name), kind, len(raw))
                self.assertTrue(packet.startswith(header + name))
                self.assertEqual(packet_sizes(packet), (len(raw), len(packet) - len(header + name)))
                self.assertEqual(decode_message(packet, registry=self.registry), source)

    def test_unknown_wire_name_does_not_load_code(self):
        packet = encode_message(b"sample", self.plugin)
        with patch("t2tpacker.codecs.import_module") as importer:
            with self.assertRaisesRegex(ValueError, PLUGIN_NAME):
                decode_message(packet)
        importer.assert_not_called()

    def test_plugin_decoder_receives_limit_and_must_return_exact_bytes(self):
        packet = encode_message(b"x", self.plugin)
        for invalid in ("x", b"", b"xy"):
            with self.subTest(result=invalid):
                with patch.object(self.plugin.codec, "decompress", return_value=invalid) as decode:
                    with self.assertRaisesRegex(ValueError, "decoded type or size"):
                        decode_message(packet, registry=self.registry)
                decode.assert_called_once_with(packet[HEADER.size + len(PLUGIN_NAME):], max_output_size=1)

    def test_invalid_v2_envelope_and_oversized_output(self):
        name = PLUGIN_NAME.encode("ascii")
        complete = encode_message(b"example", self.plugin)
        packets = (
            (HEADER.pack(MAGIC, NAMED_VERSION, len(name), BINARY, 0) + name[:-1], "name length"),
            (HEADER.pack(MAGIC, NAMED_VERSION, 1, BINARY, 0) + b"\xff", "codec name"),
            (HEADER.pack(MAGIC, NAMED_VERSION, 4, BINARY, 0) + b"gzip", "requires a v1 packet"),
            (complete[:-1], "complete zlib stream"),
            (HEADER.pack(MAGIC, NAMED_VERSION, len(name), BINARY, 1) + complete[HEADER.size:],
             "output limit"),
        )
        for packet, error in packets:
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, error):
                    decode_message(packet, registry=self.registry)


class ConfigurationTests(unittest.TestCase):
    def test_legacy_config_and_yaml_merge(self):
        config = parse_yaml("""
upstream: &upstream
  host: 127.0.0.1
  port: 6780
downstream:
  <<: *upstream
  port: 7680
compression:
  algorithm: none
  gzip_level: 7
""")
        self.assertEqual(config.algorithm, "none")
        self.assertEqual(config.gzip_level, 7)
        self.assertEqual(config.build_registry().names, ("gzip", "none"))
        self.assertEqual(config.collector.port, 6780)
        self.assertEqual(config.terminal.port, 7680)

    def test_canonical_endpoint_keys_and_conflicting_legacy_key(self):
        config = parse_yaml("collector: {port: 6780}\nterminal: {port: 7680}\n")
        self.assertEqual(config.collector.port, 6780)
        self.assertEqual(config.terminal.port, 7680)
        with self.assertRaisesRegex(ValueError, "collector 和 upstream"):
            parse_yaml("collector: {}\nupstream: {}\n")

    def test_shared_algorithms_file_selects_wire_codec_and_preserves_hooks(self):
        config = replace(load_config(PROJECT / "config.example.yaml", ALGORITHMS_TEMPLATE), gzip_level=5)
        self.assertEqual(config.algorithm, "gzip")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            algorithms = path.with_name("algorithms.yaml")
            save_config(path, config, create=True)
            save_algorithms(algorithms, config, create=True)
            original = path.read_bytes()
            self.assertEqual(set(yaml.safe_load(original)), {"collector", "terminal"})
            initial = load_config(path)
            self.assertEqual(initial, config)
            terminal_registry = initial.build_registry()
            source = "采集数据".encode()
            gzip_packet = encode_message(source, initial.build_registry().by_name(initial.algorithm))
            self.assertEqual(HEADER.unpack_from(gzip_packet)[:3], (MAGIC, VERSION, Algorithm.GZIP))
            self.assertEqual(decode_message(gzip_packet, registry=terminal_registry), source)

            with patch("t2tpacker.__main__.ask_algorithm", return_value=PLUGIN_NAME):
                selected, _ = interactive_config(path)
            self.assertEqual(selected, replace(config, algorithm=PLUGIN_NAME))
            saved = load_config(path)
            self.assertEqual(saved, selected)
            self.assertEqual(path.read_bytes(), original)

            zlib_packet = encode_message(source, saved.build_registry().by_name(saved.algorithm))
            plugin_name = PLUGIN_NAME.encode("ascii")
            self.assertEqual(HEADER.unpack_from(zlib_packet)[:3], (MAGIC, NAMED_VERSION, len(plugin_name)))
            self.assertEqual(zlib_packet[HEADER.size:HEADER.size + len(plugin_name)], plugin_name)
            self.assertEqual(decode_message(zlib_packet, registry=terminal_registry), source)

    def test_external_file_takes_precedence_over_legacy_config(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "network.yaml"
            path.write_text("collector: {port: 6780}\ncompression: {algorithm: none}\n", encoding="utf-8")
            self.assertEqual(load_config(path).algorithm, "none")

            algorithms = path.with_name("algorithms.yaml")
            algorithms.write_text("compression: {algorithm: gzip, gzip_level: 7}\n", encoding="utf-8")
            config = load_config(path)
            self.assertEqual((config.collector.port, config.algorithm, config.gzip_level), (6780, "gzip", 7))
            explicit = load_config(path, ALGORITHMS_TEMPLATE)
            self.assertEqual((explicit.algorithm, explicit.gzip_level), ("gzip", 1))
            self.assertIn(PLUGIN_NAME, explicit.plugins)
            with self.assertRaises(FileNotFoundError):
                load_config(path, path.with_name("missing-algorithms.yaml"))

            algorithms.write_text("compression: {algorithm: [}\n", encoding="utf-8")
            self.assertEqual(load_connections(path).collector.port, 6780)
            with self.assertRaisesRegex(ValueError, "algorithms.yaml.*YAML 解析失败"):
                load_config(path)

    def test_first_start_creates_separate_yaml_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            with patch("builtins.input", side_effect=("y", "127.0.0.2", "", "2")), patch("builtins.print"):
                config, _ = interactive_config(path)

            self.assertEqual(config, load_config(path))
            self.assertEqual(config.collector.host, "127.0.0.2")
            self.assertEqual(config.algorithm, "none")
            self.assertEqual(set(yaml.safe_load(path.read_bytes())), {"collector", "terminal"})
            self.assertEqual(set(yaml.safe_load(path.with_name("algorithms.yaml").read_bytes())), {"compression"})

    def test_explicit_algorithms_file_stays_read_only_in_interactive_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            path.write_text("{}\n", encoding="utf-8")
            profile = path.with_name("preset.yaml")
            original = ALGORITHMS_TEMPLATE.read_bytes()
            profile.write_bytes(original)

            with patch("t2tpacker.__main__.ask_algorithm", return_value="none"):
                selected, _ = interactive_config(path, profile)
            self.assertEqual(selected.algorithm, "none")
            self.assertEqual(profile.read_bytes(), original)
            self.assertFalse(path.with_name("algorithms.yaml").exists())

    def test_duplicate_names_and_unknown_selection(self):
        with self.assertRaisesRegex(ValueError, "名称重复.*gzip"):
            parse_yaml("compression: {plugins: {gzip: {factory: x:y}}}")
        with self.assertRaisesRegex(yaml.YAMLError, "重复的配置键.*test.sample"):
            parse_yaml("""
compression:
  plugins:
    test.sample: {factory: x:y}
    test.sample: {factory: x:z}
""")
        with self.assertRaisesRegex(ValueError, "未注册.*missing.codec"):
            parse_yaml("compression: {algorithm: missing.codec}")

    def test_import_failure_names_plugin_and_factory(self):
        config = parse_yaml("compression: {plugins: {test.sample: {factory: missing_test_module:make}}}")
        with self.assertRaisesRegex(ValueError, "test.sample.*missing_test_module:make"):
            config.build_registry()
