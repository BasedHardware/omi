"""Verify the Listen cutover against exact serving Kubernetes identities."""

import pytest

from scripts.pusher_canary_cluster import verify_listen_cutover


def get_fixture(url, *, endpoint_uid='pod-id', dormant=0):
    deployment = 'dev-omi-backend-listen'
    namespace = 'dev-omi-backend'
    objs = {
        'deployment': {
            'metadata': {'name': deployment, 'namespace': namespace, 'uid': 'deployment-id', 'generation': 2},
            'spec': {'replicas': 1},
            'status': {
                'observedGeneration': 2,
                **dict.fromkeys(('updatedReplicas', 'availableReplicas', 'readyReplicas', 'replicas'), 1),
            },
        },
        'deployments': {
            'items': [
                {
                    'metadata': {'name': deployment + '-velma-canary', 'uid': 'old'},
                    'spec': {'replicas': dormant},
                    'status': {},
                }
            ],
        },
        'endpointslices': {
            'items': [
                {
                    'endpoints': [
                        {
                            'conditions': {'ready': True},
                            'targetRef': {
                                'kind': 'Pod',
                                'name': 'listen-a',
                                'uid': endpoint_uid,
                                'namespace': namespace,
                            },
                        }
                    ]
                }
            ],
        },
        'replicasets': {
            'items': [
                {
                    'metadata': {
                        'uid': 'rs-id',
                        'ownerReferences': [{'kind': 'Deployment', 'uid': 'deployment-id', 'controller': True}],
                    }
                }
            ],
        },
        'pods': {
            'items': [
                {
                    'metadata': {
                        'name': 'listen-a',
                        'uid': 'pod-id',
                        'ownerReferences': [{'kind': 'ReplicaSet', 'uid': 'rs-id', 'controller': True}],
                    },
                    'status': {'conditions': [{'type': 'Ready', 'status': 'True'}]},
                    'spec': {'containers': [{'env': [{'name': 'HOSTED_PUSHER_API_URL', 'value': url}]}]},
                }
            ],
        },
    }
    return lambda method, resource, *args: objs[resource]


def test_cutover_requires_complete_ready_fleet_and_fences_dormant_workloads():
    deployment, gateway = 'dev-omi-backend-listen', 'http://reviewed-gateway:8080'
    assert verify_listen_cutover(get_fixture(gateway), deployment, gateway) == frozenset({'pod-id'})
    with pytest.raises(ValueError, match='reviewed Pusher gateway URL'):
        verify_listen_cutover(get_fixture('http://legacy-pusher'), deployment, gateway)
    with pytest.raises(ValueError, match='exact ready deployment'):
        verify_listen_cutover(get_fixture(gateway, endpoint_uid='different-uid'), deployment, gateway)
    with pytest.raises(ValueError, match='deployment must be at zero'):
        verify_listen_cutover(get_fixture(gateway, dormant=1), deployment, gateway)
