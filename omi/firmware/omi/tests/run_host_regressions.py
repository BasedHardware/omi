#!/usr/bin/env python3
"""Compile current CV1 source with explicit host shims; never accesses hardware."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New evidence directory; existing paths are refused")
    parser.add_argument("--cv1-baseline", action="store_true", help="Also compare BLE and storage against public CV1 .24")
    args = parser.parse_args()
    tests = Path(__file__).resolve().parent
    app = tests.parent
    fixtures = tests / "host"
    output = args.output.resolve() if args.output else Path(tempfile.mkdtemp(prefix="omi-cv1-host-"))
    if args.output:
        output.mkdir(parents=True, exist_ok=False)
    compiler = shlex.split(os.environ.get("CC", "cc"))
    report = {
        "state": "running",
        "layer": "host C with explicit Zephyr/Opus/GATT shims",
        "hardware_access": False,
        "commands": [],
        "output": str(output),
    }
    inputs = [app / "src/lib/core" / name for name in ("codec.c", "codec.h", "config.h", "utils.h", "transport.c")]
    storage_sources = ("storage.c", "storage.h", "custody.c", "custody.h", "sd_card.h", "transport.h", "utils.h")
    if args.cv1_baseline:
        inputs += [app / "src/lib/core" / name for name in storage_sources if name != "utils.h"]
        inputs.append(app / "src/rtc.h")
    inputs += [app / "src" / name for name in ("diagnostics.c", "diagnostics.h", "diagnostics_packet.c")]
    inputs += [app / "omi.conf", tests / "diagnostics_packet_test.c"]
    inputs += [app / "src/imu.c", app / "src/imu.h", fixtures / "temperature_test.c"]

    def digests():
        return {str(path.relative_to(app)): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}

    def save():
        (output / "results.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(name, command, expected=0):
        result = subprocess.run(command, cwd=output, capture_output=True, text=True, timeout=30)
        report["commands"].append(
            {
                "name": name,
                "command": command,
                "exit_code": result.returncode,
                "expected_exit_code": expected,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
        )
        save()
        if result.returncode != expected:
            raise RuntimeError(name + " failed; see results.json")
        print("PASS " + name)
        return result

    try:
        if not compiler or not shutil.which(compiler[0]):
            raise RuntimeError("C compiler unavailable; install a compiler with UBSan support, or set CC")
        report["source_sha256"] = digests()
        flags = compiler + ["-std=c11", "-Wall", "-Wextra", "-fsanitize=undefined", "-fno-sanitize-recover=all"]
        shim = fixtures / "diagnostics-stubs"
        includes = ["-I" + str(shim), "-I" + str(app / "src")]
        run(
            "diagnostics-object",
            flags
            + ["-Werror"]
            + includes
            + ["-c", str(app / "src/diagnostics.c"), "-o", str(output / "diagnostics.o")],
        )
        (output / "clock.c").write_text("#include <stdint.h>\nint64_t test_uptime;\n")
        copied = output / "source/lib/core"
        copied.mkdir(parents=True)
        for name in ("codec.c", "codec.h", "config.h", "utils.h"):
            shutil.copyfile(app / "src/lib/core" / name, copied / name)
        shutil.copyfile(fixtures / "codec_regression.c", output / "codec_regression.c")
        run(
            "codec-compile",
            flags
            + [
                "-DCONFIG_OMI_CODEC_OPUS=1",
                "-DCONFIG_OMI_CODEC_OPUS_BITRATE=32000",
                "-I" + str(fixtures / "codec-stubs"),
                "-I" + str(app / "src"),
                str(output / "codec_regression.c"),
                str(output / "clock.c"),
                str(output / "diagnostics.o"),
                "-o",
                str(output / "codec"),
            ],
        )
        run("codec", [str(output / "codec")])
        # Compile the production I2C/HCI reads against controlled driver responses.
        imu = (app / "src/imu.c").read_text()
        transport = (app / "src/lib/core/transport.c").read_text()
        phy_start = transport.index("#define PHY_UPDATE_RETRY_COUNT")
        phy_end = transport.index("static void update_data_length", phy_start)
        (output / "phy.inc").write_text(transport[phy_start:phy_end])
        for variant, phy, bitrate, timeout in (
            ("control", 2, 32000, 5000),
            ("phy-1m", 1, 32000, 5000),
            ("param-timeout-1500", 2, 32000, 1500),
            ("param-timeout-2000", 2, 32000, 2000),
            ("celt-24k", 2, 24000, 5000),
        ):
            config = (app / "omi.conf").read_text()
            if variant != "control":
                config += "\n" + (app / f"bench/overlay-{variant}.conf").read_text()
            values = dict(line.split("=", 1) for line in config.splitlines() if line.startswith("CONFIG_"))
            assert values["CONFIG_BT_PERIPHERAL_PREF_TIMEOUT"] == "600"
            assert int(values.get("CONFIG_BT_CONN_PARAM_UPDATE_TIMEOUT", 5000)) == timeout
            assert values["CONFIG_BT_AUTO_PHY_UPDATE"] == ("n" if phy == 1 else "y")
            prefer = int(values.get("CONFIG_OMI_PREFER_PHY_1M") == "y")
            rate = values.get("CONFIG_OMI_CODEC_OPUS_BITRATE", "32000")
            run(variant + "-compile", flags + [
                "-Werror", "-iquote", str(output), "-DCONFIG_OMI_NATIVE_SIM=1", "-DCONFIG_OMI_CODEC_OPUS=1",
                f"-DCONFIG_OMI_PREFER_PHY_1M={prefer}", f"-DCONFIG_OMI_CODEC_OPUS_BITRATE={rate}",
                f"-DEXPECT_PHY={phy}", f"-DEXPECT_RATE={bitrate}", str(fixtures / "bench.c"), "-o", variant,
            ])
            run(variant, [str(output / variant)])
        core = app / "src/lib/core"
        for name, start, end in (
            ("pack", "static uint8_t storage_temp_data", "\n#endif\n\n/* One borrowed"),
            ("send", "static bool send_storage_frame", "#define STORAGE_PACK_IDLE"),
            ("frame", "static void push_storage_frame(", "void pusher(void)"),
        ):
            begin = transport.index(start)
            block = transport[begin : transport.index(end, begin)]
            (output / f"rf_{name}.inc").write_text(block)
        run("weak-rf-compile", flags + ["-Werror", "-iquote", str(core), "-iquote", str(output),
            str(fixtures / "weak_rf.c"), str(core / "custody.c"), "-o", "weak-rf"])
        run("weak-rf", [str(output / "weak-rf")])
        (output / "temperature_reads.inc").write_text(
            imu[imu.index("#define LSM6DS_REG_STATUS") : imu.index("static void lsm6dsl_force_minimal_run_mode")]
            + transport[transport.index("static int8_t read_soc_temperature") : transport.index("static K_SEM_DEFINE(temperature_stop")]
        )
        shutil.copyfile(fixtures / "temperature_test.c", output / "temperature_test.c")
        cases = [
            ("temperature", [output / "temperature_test.c"]),
            ("packet", [app / "src/diagnostics_packet.c", tests / "diagnostics_packet_test.c"]),
            (
                "boundary",
                [app / "src/diagnostics.c", app / "src/diagnostics_packet.c", fixtures / "diagnostics_boundary_test.c"],
            ),
        ]
        for name, sources in cases:
            run(
                name + "-compile",
                flags + ["-Werror", "-pedantic"] + includes + list(map(str, sources)) + ["-o", str(output / name)],
            )
            run(name, [str(output / name)])
        start = transport.index("#define CONN_PARAM_MAX_RETRIES")
        end = transport.index("// Connection Callbacks", start)
        block = transport[start:end]
        for function, statement in (
            ("_transport_connected", "conn_params_start();"),
            ("_transport_disconnected", "conn_params_stop();"),
            ("transport_off", "conn_params_stop();"),
            ("_le_param_updated", "conn_params_changed(conn);"),
        ):
            begin = transport.index(function + "(")
            finish = transport.index("\n}\n", begin)
            if transport[begin:finish].count(statement) != 1:
                raise RuntimeError("Missing connection profile lifecycle hook: " + function)
        preferred = [
            "#define " + line.replace("=", " ", 1)
            for line in (app / "omi.conf").read_text().splitlines()
            if line.startswith("CONFIG_BT_PERIPHERAL_PREF_")
        ]
        block = "\n".join(preferred) + "\n" + block
        (output / "conn_params_block.inc").write_text(block)
        shutil.copyfile(fixtures / "conn_params_regression.c", output / "conn_params_regression.c")
        run(
            "conn-params-compile",
            flags
            + ["-Werror", "-pedantic"]
            + includes
            + [str(output / "conn_params_regression.c"), "-o", str(output / "conn_params")],
        )
        run("conn-params", [str(output / "conn_params")])
        if args.cv1_baseline:
            public_sha = "2fd0a9d94f238b6c338d6c67aec1e77f783159d9"  # Omi_CV1_v3.0.24
            report["cv1_baseline_sha"] = public_sha
            public_transport = subprocess.check_output(
                ["git", "show", f"{public_sha}:omi/firmware/omi/src/lib/core/transport.c"],
                cwd=app,
                text=True,
                timeout=10,
            )
            request_start = public_transport.index("#define CONN_PARAM_RETRY_COUNT")
            request_end = public_transport.index("static void update_phy(struct bt_conn *conn)\n{", request_start)
            callback_start = public_transport.index("static void _le_param_updated(")
            callback_end = public_transport.index("static void _le_phy_updated(", callback_start)
            baseline = public_transport[request_start:request_end] + public_transport[callback_start:callback_end]
            (output / "conn_params_baseline_block.inc").write_text(baseline)
            run(
                "conn-params-baseline-compile",
                flags
                + ["-Werror", "-pedantic", "-DOMI_CV1_BLE_BASELINE=1"]
                + includes
                + [str(output / "conn_params_regression.c"), "-o", str(output / "conn_params_baseline")],
            )
            run("conn-params-baseline", [str(output / "conn_params_baseline")])
            baseline_core = output / "baseline-core"
            baseline_core.mkdir()
            for filename in storage_sources:
                (baseline_core / filename).write_bytes(
                    subprocess.check_output(
                        ["git", "show", f"{public_sha}:omi/firmware/omi/src/lib/core/{filename}"], cwd=app, timeout=10
                    )
                )
            core = app / "src/lib/core"
            for name, source, source_flag in (
                ("storage", core, []),
                ("storage-baseline", baseline_core, ['-DOMI_CV1_BASELINE_STORAGE_SOURCE="storage.c"']),
            ):
                run(
                    name + "-compile",
                    flags
                    + ["-Werror", "-Wno-unused-parameter", "-Wno-unused-variable", "-I" + str(tests / "stubs")]
                    + ["-iquote", str(source), "-iquote", str(app / "src"), "-iquote", str(core)]
                    + source_flag
                    + [str(tests / "test_storage.c"), str(source / "custody.c"), "-o", str(output / name)],
                )
                run(name, [str(output / name)])
        start = "/* One snapshot per connection."
        end = "static struct bt_gatt_attr diagnostics_service_attr"
        if transport.count(start) != 1 or transport.count(end) != 1:
            raise RuntimeError("Production diagnostics block moved; review extraction rather than use a stale copy")
        block = transport[transport.index(start) : transport.index(end)]
        (output / "diagnostics_gatt_block.inc").write_text(block)
        shutil.copyfile(fixtures / "diagnostics_cache_regression.c", output / "cache_regression.c")
        run(
            "coherent-cache-compile",
            flags
            + ["-Werror", "-pedantic", "-pthread"]
            + includes
            + [
                str(app / "src/diagnostics.c"),
                str(app / "src/diagnostics_packet.c"),
                str(output / "cache_regression.c"),
                "-o",
                str(output / "cache"),
            ],
        )
        run("coherent-cache", [str(output / "cache")])
        rejected = run(
            "EATT-negative",
            compiler
            + [
                "-std=c11",
                "-DCONFIG_BT_EATT=1",
                "-I" + str(app / "src"),
                "-c",
                str(output / "cache_regression.c"),
                "-o",
                str(output / "eatt.o"),
            ],
            expected=1,
        )
        if "Diagnostics long reads require a single ATT bearer" not in rejected.stderr:
            raise RuntimeError("Compile failed for a reason other than the expected EATT guard")
        report["source_unchanged"] = digests() == report["source_sha256"]
        if not report["source_unchanged"] or transport.count("diagnostics_reset_read_cache(conn);") != 2:
            raise RuntimeError("Source changed during tests or connection lifecycle reset hooks changed")
        report["state"] = "passed"
    except Exception as error:
        report.update(state="failed", error=str(error))
    save()
    print(str(output / "results.json"))
    return 0 if report["state"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
