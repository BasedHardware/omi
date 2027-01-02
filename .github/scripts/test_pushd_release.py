import json
import os
import unittest
from io import StringIO
from unittest.mock import patch

import pushd_release as release


def receipt():
    return dict(
        source="a" * 40,
        digest="sha256:" + "b" * 64,
        max_percent=100,
        expires_unix=4200000000,
        c0_minutes=120,
        matched=500,
        opcode103=50,
        reconnects=13,
        missing=0,
        mismatched=0,
        drops=0,
        proof_floor=True,
        writer=True,
        app_authorization=True,
        sync_headroom=True,
        learning_readback=True,
        finalization=True,
        mirror_drained=True,
        python_headroom=True,
        rollback_armed=True,
        learning_invoker="learn-test@based-hardware.iam.gserviceaccount.com",
    )


class PushdReleaseTest(unittest.TestCase):
    def test_gates(self):
        ok = receipt()
        for field, value in dict(
            source="stale",
            digest="stale",
            expires_unix=1,
            c0_minutes=119,
            matched=499,
            opcode103=49,
            reconnects=12,
            mismatched=1,
            missing=1,
            drops=1,
            writer="true",
            proof_floor=False,
            learning_invoker=release.WRITER,
            sync_headroom=False,
            app_authorization=False,
            finalization=False,
            learning_readback=False,
            mirror_drained=False,
            rollback_armed=False,
            python_headroom=False,
        ).items():
            with self.subTest(field=field), self.assertRaises(SystemExit):
                release.approval({**ok, field: value}, ok["source"], ok["digest"], 1)

    def test_rollback_only_publishes_off(self):
        with patch.object(release.subprocess, "run") as run, patch.object(
            release, "get", return_value={"data": {"route": "off"}}
        ):
            release.route("off")
            run.assert_called_once()
            obj = json.loads(run.call_args.kwargs["input"])
            release.route("off")
            again = json.loads(run.call_args.kwargs["input"])
            self.assertNotEqual(obj["metadata"]["annotations"], again["metadata"]["annotations"])
            self.assertEqual((obj["metadata"]["name"], obj["data"]), ("prod-omi-pushd-route", {"route": "off"}))

    def test_writer_before_route_and_no_redeploy_on_ramp(self):
        ok = receipt()
        env = dict(
            SOURCE=ok["source"], PUSHD_DIGEST=ok["digest"], PUSHD_SERVE_APPROVAL=json.dumps(ok), PUSHD_PERCENT="1"
        )
        with patch.dict(os.environ, env), patch.object(release, "get", return_value={}) as get, patch.object(
            release, "preflight"
        ), patch.object(release.subprocess, "run") as run, patch.object(
            release, "verify", side_effect=SystemExit
        ) as verify, patch.object(
            release, "route"
        ) as route:
            get.side_effect = [{}, {"spec": {"template": {"metadata": {"labels": {}}}}}]
            with self.assertRaises(SystemExit):
                release.serve()
            get.side_effect = None
            route.assert_not_called()
            self.assertIn("helm", run.call_args.args[0])
            verify.side_effect = None
            verify.return_value = True
            run.reset_mock()
            os.environ["PUSHD_PERCENT"] = "100"
            with self.assertRaises(SystemExit):
                release.serve()
            get.return_value = {"data": {"route": "serve:1"}}
            with self.assertRaises(SystemExit):
                release.serve()
            route.assert_not_called()
            os.environ["PUSHD_SERVE_APPROVAL"] = json.dumps({**ok, "canary_readback": True})
            release.serve()
            run.assert_not_called()
            route.assert_called_once_with("serve:100", get.return_value)

    def test_preflight_requires_both_proofs_and_finalization(self):
        proof_images = {"record-seal-repair": "repair-image", "record-seal-sweeper": "sweeper-image"}
        gate = dict(proof_images=proof_images, python_min_ready=30, listen_image="listener")
        env = dict(
            LISTEN_FINALIZATION_DISPATCH_MODE="cloud_tasks",
            LISTEN_LOCAL_BYOK_FINALIZATION_ENABLED="true",
            LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED="true",
            LISTEN_PUSHD_MIRROR_PERCENT="0",
            LISTEN_PUSHD_ROUTE_MODE="shadow",
        )
        deployment = dict(
            metadata=dict(generation=1),
            spec=dict(replicas=30),
            status=dict(observedGeneration=1, replicas=30, readyReplicas=30, updatedReplicas=30, availableReplicas=30),
        )
        pod = dict(
            volumes=[dict(name="pushd-route", configMap=dict(name=release.ROUTE))],
            containers=[
                dict(
                    name="backend-listen",
                    image="listener",
                    env=[],
                    envFrom=[dict(configMapRef=dict(name="config"))],
                    volumeMounts=[dict(name="pushd-route", mountPath="/var/run/omi-pushd")],
                )
            ],
        )
        deployment["spec"]["template"] = {"spec": pod}
        pins = {name: "false" for name in proof_images}
        coverage = {name: "pusher,pushd" for name in proof_images}

        slots = {"prod-omi-backend-listen": {}, "prod-omi-backend-listen-slot-b": deployment}

        def get(kind, name, *args):
            if kind == "configmap":
                return {"data": env}
            if kind == "deployment":
                return slots.get(name, deployment)
            prefix = name.upper().replace("-", "_")
            worker = dict(
                image=proof_images[name],
                env=[
                    dict(name=prefix + "_ENABLED", value="true"),
                    dict(name="GO_RECORD_SEAL", value=pins[name]),
                    dict(name=prefix + "_MODE", value="apply"),
                    dict(name="RECORD_PRODUCER_PROOF_COVERAGE", value=coverage[name]),
                ],
            )
            return dict(spec=dict(jobTemplate=dict(spec=dict(template=dict(spec=dict(containers=[worker]))))))

        with patch.object(release, "get", side_effect=get):
            release.preflight(gate)
            with patch.dict(pins, {name: "true" for name in pins}):
                with self.assertRaises(SystemExit):
                    release.preflight(gate)
                release.preflight({**gate, "record_seal": True})
            with patch.dict(
                slots,
                {"prod-omi-backend-listen": {"spec": {"replicas": 1}, "status": {}, "metadata": {"generation": 1}}},
            ), self.assertRaises(SystemExit):
                release.preflight(gate)
            with patch.dict(slots, {"prod-omi-backend-listen-slot-b": {}}), self.assertRaises(SystemExit):
                release.preflight(gate)
            for name in coverage:
                with patch.dict(coverage, {name: "pusher"}), self.assertRaises(SystemExit):
                    release.preflight(gate)
            for key in env:
                with patch.dict(env, {key: "invalid"}), self.assertRaises(SystemExit):
                    release.preflight(gate)
            with self.assertRaises(SystemExit):
                release.preflight({**gate, "python_min_ready": 31})

    def test_fewer_than_ten_ready_replicas_cannot_open(self):
        deployment = dict(
            metadata=dict(generation=1),
            spec=dict(replicas=10),
            status=dict(observedGeneration=1, replicas=10, readyReplicas=9, updatedReplicas=10, availableReplicas=9),
        )
        with patch.object(release, "get", return_value=deployment):
            self.assertFalse(release.verify(receipt()["digest"], receipt()["learning_invoker"]))

    def test_writer_teardown_requires_fresh_drain_for_this_stop(self):
        proof = dict(receipt(), sessions_drained=True, drained_route_version="42")
        state = {"data": {"route": "off"}, "metadata": {"resourceVersion": "42"}}
        writer = {
            "image": "gcr.io/based-hardware/workerd@" + proof["digest"],
            "env": [{"name": "PUSHD_MODE", "value": "serve"}],
        }
        deploy = dict(spec=dict(template=dict(spec=dict(containers=[writer]))))
        env = dict(
            PUSHD_SERVE_APPROVAL=json.dumps(proof),
            SOURCE=proof["source"],
            PUSHD_DIGEST=proof["digest"],
            GITHUB_OUTPUT="output",
        )
        with patch.dict(os.environ, env), patch.object(
            release, "get", side_effect=lambda kind, *_: state if kind == "configmap" else deploy
        ), patch("builtins.open", return_value=StringIO()) as output:
            for mode in ("pushd-install", "pushd-mirror", "pushd-mirror-stop"):
                with self.assertRaises(SystemExit):
                    release.dark_guard(mode)
            for change in ({"drained_route_version": "41"}, {"sessions_drained": False}, {"expires_unix": 0}):
                with patch.dict(os.environ, PUSHD_SERVE_APPROVAL=json.dumps({**proof, **change})), self.assertRaises(
                    SystemExit
                ):
                    release.dark_guard("pushd-rollback")
            output.assert_not_called()
            release.dark_guard("pushd-rollback")
            output.assert_called_once_with("output", "a")

    def test_stopped_writer_must_still_match_approved_invoker(self):
        env = dict(
            SPEAKER_LEARNING_TASKS_INVOKER_SA=receipt()["learning_invoker"],
            SPEAKER_LEARNING_TASKS_HANDLER_URL=release.HANDLER,
            PUSHD_SPEAKER_LEARNING="live",
            PUSHD_SPEAKER_LEARNING_READBACK="approved",
        )
        release.check_learning(env, receipt()["learning_invoker"])
        with self.assertRaises(SystemExit):
            release.check_learning(env, "changed@based-hardware.iam.gserviceaccount.com")


if __name__ == "__main__":
    unittest.main()
