*** Settings ***
Documentation    Resolve Quincy using authenticated publisher jobs and complete Edge inventory.
Library          Collections
Library          quincy_fixture.py

*** Test Cases ***
A Verified Prior Publisher Allows An Expired Historical Inventory
    Given a previous Quincy Beta whose inventory has expired
    When the Quincy resolver compares Edge with Beta
    Then the newer Edge digest is eligible for qualification

A Failed Or Unrelated Prior Attempt Blocks Quincy Qualification
    FOR    ${field}    ${value}    IN
    ...    conclusion     failure
    ...    head_branch    main
    ...    run_attempt    ${1}
        Given a previous Quincy Beta whose inventory has expired
        And Set To Dictionary    ${history.previous}[run_data]    ${field}    ${value}
        When the Quincy resolver compares Edge with Beta
        Then qualification fails because the publisher is untrusted
    END

A Failed Receipt Job Blocks Quincy Qualification
    Given a previous Quincy Beta whose inventory has expired
    And Set To Dictionary    ${history.previous}[jobs][-1]    conclusion    failure
    When the Quincy resolver compares Edge with Beta
    Then Should Be Equal    ${status}    FAIL
    And Should Contain    ${result}    no unique successful Quincy receipt publication

A Receipt-Only Retry Qualifies The Original Draft
    Given a previous Quincy Beta whose inventory has expired
    And Retry Quincy    ${history.case}
    When the Quincy resolver compares Edge with Beta
    Then the newer Edge digest is eligible for qualification
    And Should Be Equal    ${result}[edge_attempt]    1
    And only the artifact from the original build was downloaded

An Admission Retry Can Reuse The Original Build
    FOR    ${draft_exists}    IN    ${True}    ${False}
        Given a previous Quincy Beta whose inventory has expired
        And Retry Quincy    ${history.case}    retry_admit=${True}    original_draft=${draft_exists}
        When the Quincy resolver compares Edge with Beta
        Then the newer Edge digest is eligible for qualification
        And only the artifact from the original build was downloaded
    END

Copied Job IDs On Partial Retries Use The Original Execution Logs
    FOR    ${retry_admit}    IN    ${True}    ${False}
        Given a previous Quincy Beta whose inventory has expired
        And Retry Quincy    ${history.case}    retry_admit=${retry_admit}
        And Copy Dependency Records    ${history.case}
        When the Quincy resolver compares Edge with Beta
        Then the newer Edge digest is eligible for qualification
        And Should Be Equal    ${history.log_reads}    ${{[(100, 1), (100, 2)]}}
        And only the artifact from the original build was downloaded
    END

An Inconsistent Copy Cannot Substitute For A Publisher Execution
    Given a previous Quincy Beta whose inventory has expired
    And Retry Quincy    ${history.case}    retry_admit=${True}
    And Copy Dependency Records    ${history.case}    changed=${True}
    When the Quincy resolver compares Edge with Beta
    Then Quincy qualification is rejected    unmatched copied publisher job

A Historically Retried Publisher Allows An Expired Beta Inventory
    Given a previous Quincy Beta whose inventory has expired
    And Retry Quincy    ${history.previous}    retry_admit=${True}
    When the Quincy resolver compares Edge with Beta
    Then the newer Edge digest is eligible for qualification
    And only the artifact from the original build was downloaded

The Retried Admission Must Download The Artifact Its Successful Stage Uploaded
    Given a previous Quincy Beta whose inventory has expired
    And Retry Quincy    ${history.case}    retry_admit=${True}
    And the attempt 2 logs record a different artifact download
    When the Quincy resolver compares Edge with Beta
    Then Quincy qualification is rejected    publisher did not use the verified inventory artifact

A Successful Retry For Another Tag Cannot Authenticate This Receipt
    Given a previous Quincy Beta whose inventory has expired
    And Retry Quincy    ${history.case}
    And the attempt 2 logs record publication of another tag
    When the Quincy resolver compares Edge with Beta
    Then Quincy qualification is rejected    Quincy receipt job published a different tag

A Publication Cannot Reuse An Unrelated Successful Build
    Given a previous Quincy Beta whose inventory has expired
    And Retry Quincy    ${history.case}    retry_admit=${True}
    And Set To Dictionary    ${history.case}[jobs][0]    head_sha    unrelated
    When the Quincy resolver compares Edge with Beta
    Then Quincy qualification is rejected    missing or untrusted successful Quincy Stage

A Historical Receipt Must Match The Revision From The Successful Build
    Given a previous Quincy Beta whose inventory has expired
    And Set To Dictionary    ${history.previous}[jobs][0][steps][0]
    ...    started_at    2026-12-11T09:37:00Z
    ...    completed_at    2026-12-11T09:37:01Z
    When the Quincy resolver compares Edge with Beta
    Then Quincy qualification is rejected    Quincy revision does not match the successful stage

A Fresh Duplicate Qualifies When The Older Inventory Has Expired
    Given an Edge digest with an expired earlier Quincy receipt
    And Remove Quincy Beta    ${history}
    When the Quincy resolver compares Edge with Beta
    Then Quincy qualification uses the fresh inventory

A Fresh Duplicate Preserves The Older Digest's Admission Date
    Given an Edge digest with an expired earlier Quincy receipt
    When the Quincy resolver compares Edge with Beta
    Then Quincy qualification is rejected    beta is not older

An Untrusted Earlier Duplicate Blocks Qualification
    Given an Edge digest with an expired earlier Quincy receipt
    And Set To Dictionary    ${history.other_receipts}[0][run_data]    head_branch    main
    When the Quincy resolver compares Edge with Beta
    Then qualification fails because the publisher is untrusted

An Edge Digest With Only Expired Inventory Is Ineligible
    Given a previous Quincy Beta whose inventory has expired
    And Set To Dictionary    ${history.case}[artifact]    expired    ${True}
    When the Quincy resolver compares Edge with Beta
    Then Quincy qualification is rejected    no retained Quincy inventory

*** Keywords ***
A previous Quincy Beta whose inventory has expired
    ${history}=    Quincy History
    VAR    ${history}    ${history}    scope=TEST

The Quincy resolver compares Edge with Beta
    ${status}    ${result}=    Run Keyword And Ignore Error    Resolve Quincy    ${history}
    VAR    ${status}    ${status}    scope=TEST
    VAR    ${result}    ${result}    scope=TEST

The newer Edge digest is eligible for qualification
    Should Be Equal    ${status}    PASS    ${result}
    Should Be Equal    ${result}[state]    qualify
    Should Be Equal    ${result}[previous]    ${history.previous}[pinned]
    Should Be Equal    ${result}[digest]    ${history.case}[pinned]

Qualification fails because the publisher is untrusted
    Quincy qualification is rejected    untrusted publisher run or attempt

Quincy qualification is rejected
    [Arguments]    ${message}
    Should Be Equal    ${status}    FAIL
    Should Contain    ${result}    ${message}

Only the artifact from the original build was downloaded
    Should Be Equal    ${history.artifact_reads}    ${{[777]}}

The attempt 2 logs record a different artifact download
    ${override}=    Create Dictionary    downloaded_id=${778}
    Set To Dictionary    ${history.log_overrides}    ${{(100, 2)}}    ${override}

The attempt 2 logs record publication of another tag
    ${override}=    Create Dictionary    published_tag=other
    Set To Dictionary    ${history.log_overrides}    ${{(100, 2)}}    ${override}

An Edge digest with an expired earlier Quincy receipt
    ${history}=    Quincy History With Duplicate
    VAR    ${history}    ${history}    scope=TEST

Quincy qualification uses the fresh inventory
    Should Be Equal    ${status}    PASS    ${result}
    Should Be Equal    ${result}[state]    qualify
    Should Be Equal    ${result}[revision]    ${history.case}[revision]
    Only the artifact from the original build was downloaded
