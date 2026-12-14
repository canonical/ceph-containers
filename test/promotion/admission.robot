*** Settings ***
Documentation    Authenticate legacy Tentacle and Squid receipts after publisher reruns.
Library          admission_fixture.py

*** Test Cases ***
Tentacle Qualifies After The Previous Publisher Skips A Stale Rerun
    Given an earlier successful publisher and a newer Edge digest    tentacle
    And Add Stale Rerun    ${history}
    When the release resolver compares Edge with Beta
    Then the release resolver qualifies the newer digest

Squid Qualifies After The Previous Publisher Skips A Stale Rerun
    Given an earlier successful publisher and a newer Edge digest    squid
    And Add Stale Rerun    ${history}
    When the release resolver compares Edge with Beta
    Then the release resolver qualifies the newer digest

Legacy Receipts Require A Unique Successful Job At Publication Time
    FOR    ${problem}    IN    skipped    different time    ambiguous
        Given an earlier successful publisher and a newer Edge digest    tentacle
        And Add Stale Rerun    ${history}
        And Exclude Original Success    ${history}    ${problem}
        When the release resolver compares Edge with Beta
        Then Should Be Equal    ${status}    FAIL
        And Should Contain    ${result}    edge run did not publish a unique receipt
    END

*** Keywords ***
An earlier successful publisher and a newer Edge digest
    [Arguments]    ${line}
    ${history}=    Publisher History    ${line}
    VAR    ${history}    ${history}    scope=TEST

The release resolver compares Edge with Beta
    ${status}    ${result}=    Run Keyword And Ignore Error    Resolve Standard    ${history}
    VAR    ${status}    ${status}    scope=TEST
    VAR    ${result}    ${result}    scope=TEST

The release resolver qualifies the newer digest
    Should Be Equal    ${status}    PASS    ${result}
    Should Be Equal    ${result}[state]    qualify
    Should Be Equal    ${result}[digest]    ${history.current}
    Should Be Equal    ${result}[previous]    ${history.previous}
