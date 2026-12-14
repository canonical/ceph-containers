*** Settings ***
Documentation       Test the production promotion helpers against a disposable local OCI registry.
...                 A and B are digests of two fixture images. Smoke outcomes and GitHub
...                 records are simulated; assertions read the actual registry tags.
Resource            registry.resource
Library             BetaFixture.py
Suite Setup         Start Disposable Registry
Suite Teardown      Stop Disposable Registry
Test Setup          Prepare Beta Promotion

*** Test Cases ***
Beta Rejects A Stale Digest When Edge Advances
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And The Edge Digest Is Resolved
    And Revision Is Admitted To Edge    ${REV_B}    ${B}
    When Beta Publication Is Attempted    success    success
    Then Publication Should Fail    edge changed since resolution
    And The Pinned Revision And Digest Should Be    ${REV_A}    ${A}
    And Beta Aliases Should Not Exist
    And Both Edge Aliases Should Resolve To    ${B}
    And Both Revision Tags Should Retain Their Digests
    And Other Release Tags Should Still Resolve To    ${B}
    And No Beta Writes Were Attempted

Beta Publishes Only The Tested Digest
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And The Edge Digest Is Resolved
    When Beta Publication Is Attempted    success    success
    Then Publication Should Succeed
    And Both Beta Aliases Should Resolve To    ${A}
    And Only Beta Aliases Were Written

Both Smokes Must Succeed To Publish
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And Both Beta Aliases Point To    ${A}
    And Revision Is Admitted To Edge    ${REV_B}    ${B}
    And The Edge Digest Is Resolved
    FOR    ${result}    IN    failure    skipped    cancelled    ${EMPTY}
        When Beta Publication Is Attempted    ${result}    success
        Then Publication Should Fail    both smokes must succeed
        When Beta Publication Is Attempted    success    ${result}
        Then Publication Should Fail    both smokes must succeed
    END
    And No Beta Writes Were Attempted
    And Both Beta Aliases Should Resolve To    ${A}

An Already Admitted Digest Does Not Start Qualification
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And Both Beta Aliases Point To    ${A}
    When The Edge Digest Is Resolved
    Then Beta Should Already Match Edge
    And No Beta Writes Were Attempted
    And Both Beta Aliases Should Resolve To    ${A}

An Older Run Cannot Rewind Beta
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And The Edge Digest Is Resolved
    And Revision Is Admitted To Edge    ${REV_B}    ${B}
    And A Newer Run Publishes Beta
    When Beta Publication Is Attempted    success    success
    Then Publication Should Fail    beta changed since resolution
    And Both Beta Aliases Should Resolve To    ${B}

An Older Edge Admission Cannot Rewind Beta
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And Revision Is Admitted To Edge    ${REV_B}    ${B}
    And Both Beta Aliases Point To    ${B}
    And Both Edge Aliases Point To    ${A}
    When Beta Resolution Is Attempted
    Then Resolution Should Fail    beta is not older than the sampled edge admission

Retrying The Original Run Repairs A Partial Publication
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And Both Beta Aliases Point To    ${A}
    And Revision Is Admitted To Edge    ${REV_B}    ${B}
    And The Edge Digest Is Resolved
    And The Second Beta Write Fails
    When Beta Publication Is Attempted    success    success
    Then Publication Should Fail    injected registry failure
    And Tag Should Resolve To    tentacle-beta-amd64    ${B}
    And Tag Should Resolve To    tentacle-beta    ${A}
    When Beta Resolution Is Attempted
    Then Resolution Should Fail    beta aliases disagree
    When Beta Publication Is Attempted    success    success
    Then Publication Should Succeed
    And Both Beta Aliases Should Resolve To    ${B}
    When Beta Publication Is Attempted    success    success
    Then Publication Should Succeed
    And Both Beta Aliases Should Resolve To    ${B}

A Mismatch After Publication Fails Verification
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And The Edge Digest Is Resolved
    And The Second Write Leaves The Wrong Manifest    ${B}
    When Beta Publication Is Attempted    success    success
    Then Publication Should Fail    post-write verification
    And Tag Should Resolve To    tentacle-beta    ${B}

Edge Without A Published Receipt Is Rejected
    Given Both Edge Aliases Point To    ${A}
    When Beta Resolution Is Attempted
    Then Resolution Should Fail    no published edge receipt
    And Beta Aliases Should Not Exist

Edge Aliases With Different Digests Are Rejected
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And Publish Tested Digest    ${B}    tentacle-edge
    When Beta Resolution Is Attempted
    Then Resolution Should Fail    edge aliases disagree
    And Beta Aliases Should Not Exist

A Receipt From An Untrusted Ref Fails Closed
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And The Edge Run Was On An Untrusted Ref
    When Beta Resolution Is Attempted
    Then Resolution Should Fail    untrusted edge workflow run
    And Beta Aliases Should Not Exist

A Wrong Architecture Fails Closed
    Given An Arm64 Revision Is Admitted To Edge    ${REV_A}
    When Beta Resolution Is Attempted
    Then Resolution Should Fail    not a linux/amd64 Tentacle image
    And Beta Aliases Should Not Exist

A Reassigned Revision Cannot Be Published
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And The Edge Digest Is Resolved
    And Publish Tested Digest    ${B}    ${REV_A}
    When Beta Publication Is Attempted    success    success
    Then Publication Should Fail    revision digest no longer matches
    And Beta Aliases Should Not Exist

A Registry Error Is Not A Missing Beta Alias
    Given Revision Is Admitted To Edge    ${REV_A}    ${A}
    And Beta Registry Reads Return An Error
    When Beta Resolution Is Attempted
    Then Resolution Should Fail    registry denied the request

*** Keywords ***
Prepare Beta Promotion
    Stage Two Revisions
    Configure Beta Fixture    ${REPO}

Revision Is Admitted To Edge
    [Arguments]    ${revision}    ${digest}
    Both Edge Aliases Point To    ${digest}
    Add Edge Receipt    ${revision}    ${digest}

An Arm64 Revision Is Admitted To Edge
    [Arguments]    ${revision}
    Run Checked    crane    mutate    ${REPO}:${revision}    --set-platform    linux/arm64    -t    ${REPO}:${revision}
    ${digest}=    Resolve Tag    ${revision}
    Revision Is Admitted To Edge    ${revision}    ${digest}

Both Edge Aliases Point To
    [Arguments]    ${digest}
    Publish Tested Digest    ${digest}    tentacle-edge-amd64
    Publish Tested Digest    ${digest}    tentacle-edge

Both Beta Aliases Point To
    [Arguments]    ${digest}
    Publish Tested Digest    ${digest}    tentacle-beta-amd64
    Publish Tested Digest    ${digest}    tentacle-beta

Both Beta Aliases Should Resolve To
    [Arguments]    ${digest}
    Tag Should Resolve To    tentacle-beta-amd64    ${digest}
    Tag Should Resolve To    tentacle-beta    ${digest}

Both Edge Aliases Should Resolve To
    [Arguments]    ${digest}
    Tag Should Resolve To    tentacle-edge-amd64    ${digest}
    Tag Should Resolve To    tentacle-edge    ${digest}

Both Revision Tags Should Retain Their Digests
    Tag Should Resolve To    ${REV_A}    ${A}
    Tag Should Resolve To    ${REV_B}    ${B}

Other Release Tags Should Still Resolve To
    [Arguments]    ${digest}
    FOR    ${tag}    IN    @{UNRELATED_RELEASE_TAGS}
        Tag Should Resolve To    ${tag}    ${digest}
    END

Beta Aliases Should Not Exist
    ${tags}=    Run Checked    crane    ls    ${REPO}
    Should Not Contain    ${tags}    tentacle-beta

Beta Resolution Is Attempted
    ${status}    ${detail}=    Run Keyword And Ignore Error    Resolve Tick
    VAR    ${resolution_status}    ${status}    scope=TEST
    VAR    ${resolution_detail}    ${detail}    scope=TEST

Resolution Should Fail
    [Arguments]    ${reason}
    Should Be Equal    ${resolution_status}    FAIL    Resolution unexpectedly succeeded
    Should Contain    ${resolution_detail}    ${reason}

Beta Publication Is Attempted
    [Arguments]    @{results}
    ${status}    ${detail}=    Run Keyword And Ignore Error    Publish Pinned Digest    @{results}
    VAR    ${publication_status}    ${status}    scope=TEST
    VAR    ${publication_detail}    ${detail}    scope=TEST

Publication Should Fail
    [Arguments]    ${reason}
    Should Be Equal    ${publication_status}    FAIL    Publication unexpectedly succeeded
    Should Contain    ${publication_detail}    ${reason}

Publication Should Succeed
    Should Be Equal    ${publication_status}    PASS    ${publication_detail}
