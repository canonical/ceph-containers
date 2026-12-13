*** Settings ***
Documentation    Check the collector policy on a disposable API server without storing any test Pods.
Library          Collections
Library          OperatingSystem
Library          AdmissionCases.py

*** Variables ***
${IMAGE}                ${EMPTY}
${CONTROL_NAMESPACE}    default
${OTHER_IMAGE}          ghcr.io/canonical/ceph@sha256:0000000000000000000000000000000000000000000000000000000000000000

*** Test Cases ***
The Approved Collector Changes Only Its Two IDs
    Given a stock Rook crash collector Pod review
    When the API server observes the namespace opt-in
    Then only the collector UID and GID become 64045

A Collector Already Using The Target IDs Passes Unchanged
    Given a stock Rook crash collector Pod review
    And both collector IDs are set to 64045
    When the API server dry-runs it as the ReplicaSet controller and as the administrator
    Then both review responses match

An Approved Collector With The Wrong Original ID Is Rejected
    FOR    ${field}    IN    runAsUser    runAsGroup
        Given a stock Rook crash collector Pod review
        And collector security context field ${field} is set to 168
        When the API server dry-runs it as the ReplicaSet controller
        Then admission rejects the Pod with the collector identity message
    END

A Different Image Command Or Container Name Is Outside The Policy
    ${other_command}=    Create List    /bin/true
    FOR    ${field}    ${value}    IN    image    ${OTHER_IMAGE}    command    ${other_command}    name    toolbox
        Given a stock Rook crash collector Pod review
        And set collector container field    ${field}    ${value}
        When the API server dry-runs it as the ReplicaSet controller and as the administrator
        Then the collector retains its original IDs and both review responses match
    END

Other Namespaces And Apps Are Outside The Policy
    Given a stock Rook crash collector Pod review
    And the Pod namespace is ${CONTROL_NAMESPACE}
    When the API server dry-runs it as the ReplicaSet controller and as the administrator
    Then the collector retains its original IDs and both review responses match
    Given a stock Rook crash collector Pod review
    And the Pod app label is rook-ceph-mgr
    When the API server dry-runs it as the ReplicaSet controller and as the administrator
    Then the collector retains its original IDs and both review responses match

A Collector Without A Controlling ReplicaSet Is Outside The Policy
    Given a stock Rook crash collector Pod review
    And the ReplicaSet owner does not control the Pod
    When the API server dry-runs it as the ReplicaSet controller and as the administrator
    Then the collector retains its original IDs and both review responses match

An Administrator Cannot Trigger The Rule With A ReplicaSet Owner Reference
    Given a stock Rook crash collector Pod review
    When the API server dry-runs it as the administrator
    Then the collector retains its original IDs

A Namespace Without Opt-In Leaves Its Collector Unchanged
    [Tags]    opt-in-off
    Given a stock Rook crash collector Pod review
    When the API server dry-runs it as the ReplicaSet controller and as the administrator
    Then the collector retains its original IDs and both review responses match

*** Keywords ***
The API server observes the namespace opt-in
    Wait Until Keyword Succeeds    25 seconds    1 second    Dry Run The Newly Labelled Namespace

Dry Run The Newly Labelled Namespace
    The API server dry-runs it as the ReplicaSet controller and as the administrator
    ${admitted}=    Admitted Pod    ${result}
    Should Be Equal As Integers    ${admitted}[spec][containers][0][securityContext][runAsUser]    64045

A stock Rook crash collector Pod review
    ${text}=    Get File    ${CURDIR}/collector-pod.json
    ${pod}=    Evaluate    json.loads($text.replace("__CEPH_IMAGE__", $IMAGE))    json
    VAR    ${pod}    ${pod}    scope=TEST

Both collector IDs are set to 64045
    Set To Dictionary    ${pod}[spec][containers][0][securityContext]    runAsUser=${64045}    runAsGroup=${64045}

Collector security context field ${field} is set to 168
    Set To Dictionary    ${pod}[spec][containers][0][securityContext]    ${field}    ${168}

Set collector container field
    [Arguments]    ${field}    ${value}
    Set To Dictionary    ${pod}[spec][containers][0]    ${field}    ${value}

The Pod namespace is ${namespace}
    Set To Dictionary    ${pod}[metadata]    namespace=${namespace}

The Pod app label is ${label}
    Set To Dictionary    ${pod}[metadata][labels]    app=${label}

The ReplicaSet owner does not control the Pod
    Set To Dictionary    ${pod}[metadata][ownerReferences][0]    controller=${False}

The API server dry-runs it as the ReplicaSet controller
    ${result}=    Submit Pod Dry Run    ${pod}
    VAR    ${result}    ${result}    scope=TEST

The API server dry-runs it as the administrator
    ${result}=    Submit Pod Dry Run    ${pod}    as_controller=${False}
    VAR    ${result}    ${result}    scope=TEST

The API server dry-runs it as the ReplicaSet controller and as the administrator
    The API server dry-runs it as the ReplicaSet controller
    ${baseline}=    Submit Pod Dry Run    ${pod}    as_controller=${False}
    VAR    ${baseline}    ${baseline}    scope=TEST

Only the collector UID and GID become 64045
    ${expected}=    Admitted Pod    ${baseline}
    ${security}=    Set Variable    ${expected}[spec][containers][0][securityContext]
    Should Be Equal As Integers    ${security}[runAsUser]    167
    Should Be Equal As Integers    ${security}[runAsGroup]    167
    Set To Dictionary    ${security}    runAsUser=${64045}    runAsGroup=${64045}
    ${actual}=    Admitted Pod    ${result}
    Dictionaries Should Be Equal    ${actual}    ${expected}

The collector retains its original IDs
    ${actual}=    Admitted Pod    ${result}
    Should Be Equal As Integers    ${actual}[spec][containers][0][securityContext][runAsUser]    167
    Should Be Equal As Integers    ${actual}[spec][containers][0][securityContext][runAsGroup]    167

Both review responses match
    ${expected}=    Admitted Pod    ${baseline}
    ${actual}=    Admitted Pod    ${result}
    Dictionaries Should Be Equal    ${actual}    ${expected}

The collector retains its original IDs and both review responses match
    The collector retains its original IDs
    Both review responses match

Admission rejects the Pod with the collector identity message
    Should Not Be Equal As Integers    ${result.returncode}    0
    Should Contain    ${result.stderr}    The Beta fixture requires the approved Rook crash collector to run as 64045:64045
