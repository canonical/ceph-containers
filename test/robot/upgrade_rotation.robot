*** Settings ***
Documentation     Verify a three-host cluster upgrade with optional CephX rotation.
Library           UpgradeRotation.py
Suite Setup       Provision From Image    ${FROM_IMAGE}    ${TO_IMAGE}    ${OUTPUT DIR}    ${ROTATE_CEPHX}
Suite Teardown    Finalize Upgrade    ${SUITE STATUS}

*** Variables ***
${FROM_IMAGE}    ${EMPTY}
${TO_IMAGE}      ${EMPTY}
${ROTATE_CEPHX}  false

*** Test Cases ***
Upgrade With Persisted Workloads
    Given the stable cluster has settled and all workloads have baseline data
    When Cephadm upgrades the cluster to the candidate image
    Then the upgraded cluster and workloads are healthy
    Record Upgrade Result
    IF    $ROTATE_CEPHX == 'true'
        Prepare Rotation Inventory
        When the shared monitor key is rotated with quorum preserved
        And the service keys are rotated and validated one at a time
        And the workload client keys are rotated and validated one at a time
        Then the upgraded cluster and workloads are healthy
        And every required key rotation is accounted for
    END
