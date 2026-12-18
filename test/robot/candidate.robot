*** Settings ***
Documentation    Qualify one published Beta digest on a single disposable host.
Resource         rook_beta.resource
Resource         cephadm_beta.resource
Library          CandidateSoak.py
Library          CandidateUpgrade.py

*** Variables ***
${LINE}           ${EMPTY}
${IMAGE}          ${EMPTY}
${STABLE}         ${EMPTY}
${SKIP_REASON}    ${EMPTY}

*** Test Cases ***
Rook Retains Replicated Data Throughout The Soak
    [Tags]    rook
    Given A disposable three-node Kubernetes cluster
    And Rook.Preload Ceph And Operator Images
    And Start A Private Rook Time Source
    And Wait Until Keyword Succeeds    4 minutes    5 seconds    Rook Clocks Are Synchronized
    And Rook deploys the pinned image and a client writes a RADOS object    8
    And Seed Persistent Data    rook    ${IMAGE}    ${OUTPUT DIR}
    When The Cluster Handles Repeated Creates Overwrites And Deletes
    Then Verified Writes And Deletes Cover Three Hours
    [Teardown]    Remove Rook And Check The Host

Cephadm Preserves Data Through Any Upgrade And The Full Beta Soak
    [Tags]    cephadm
    Given A Healthy Cephadm Cluster With Persistent Data
    When Cephadm Reaches The Pinned Beta
    And The Cluster Handles Repeated Creates Overwrites And Deletes
    Then Verified Writes And Deletes Cover Three Hours
    [Teardown]    Remove the Cephadm test cluster

*** Keywords ***
A Healthy Cephadm Cluster With Persistent Data
    ${source}=    Set Variable If    $STABLE    ${STABLE}    ${IMAGE}
    Provision Cluster    ${source}    ${EMPTY}    ${OUTPUT DIR}    0    ${LINE}
    Start Scenario
    The three Cephadm hosts are enrolled
    Read the running Cephadm storage digest
    A replicated RBD pool
    The RBD pool has three replicas
    Cephadm finishes healthy without crashes
    Seed Persistent Data    cephadm    ${source}    ${OUTPUT DIR}

Cephadm Reaches The Pinned Beta
    IF    $STABLE
        Upgrade To Pinned Beta    ${IMAGE}
        Cephadm finishes healthy without crashes
        Verify Cluster And Data    ${IMAGE}    upgraded
    ELSE
        Should Not Be Empty    ${SKIP_REASON}
        Log    ${SKIP_REASON}
    END

The Cluster Handles Repeated Creates Overwrites And Deletes
    ${elapsed}    ${completed}=    Exercise The Cluster    ${IMAGE}
    VAR    ${ELAPSED}    ${elapsed}    scope=TEST
    VAR    ${COMPLETED}    ${completed}    scope=TEST

Verified Writes And Deletes Cover Three Hours
    Should Be True    $ELAPSED >= 10800
    Should Be Equal As Integers    ${COMPLETED}    9000
