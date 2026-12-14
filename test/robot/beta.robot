*** Settings ***
Documentation    Qualify one immutable Ceph Edge image on two independent three-node clusters.
Resource         cephadm_beta.resource
Resource         rook_beta.resource
Suite Setup      Check the release and pinned image

*** Variables ***
${LINE}     ${EMPTY}
${IMAGE}    ${EMPTY}

*** Test Cases ***
Multinode Cephadm
    [Tags]    cephadm
    Given Three Cephadm hosts running the pinned image
    When A client writes a known payload to a replicated RBD image
    Then Three Cephadm storage hosts serve the exact data and finish healthy
    [Teardown]    Remove the Cephadm test cluster

Multinode Rook
    [Tags]    rook
    Given A disposable three-node Kubernetes cluster
    When Rook deploys the pinned image and a client writes a RADOS object
    Then Three Rook storage nodes serve the exact data and finish healthy
    [Teardown]    Remove the Rook test cluster

*** Keywords ***
Check the release and pinned image
    Should Match Regexp    ${LINE}    ^(tentacle|squid|quincy)$
    Should Match Regexp    ${IMAGE}    ^ghcr[.]io/canonical/ceph@sha256:[0-9a-f]{64}$
