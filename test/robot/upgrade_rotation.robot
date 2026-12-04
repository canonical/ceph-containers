*** Settings ***
Documentation     Upgrade a three-host cluster, then rotate its CephX keys.
Library           UpgradeRotation.py
Suite Setup       Provision From Image    ${FROM_IMAGE}    ${TO_IMAGE}    ${OUTPUT DIR}
Suite Teardown    Finalize Cluster    ${SUITE STATUS}

*** Variables ***
${FROM_IMAGE}    ${EMPTY}
${TO_IMAGE}      ${EMPTY}

*** Test Cases ***
Upgrade And Rotate CephX Keys
    Given the stable cluster has settled and all workloads have baseline data
    When Cephadm upgrades the cluster to the candidate image
    Then the upgraded cluster and workloads are healthy
    When the shared monitor key is rotated with quorum preserved
    And the service keys are rotated and validated one at a time
    And the workload client keys are rotated and validated one at a time
    Then the upgraded cluster and workloads are healthy
    And every required key rotation is accounted for
