*** Settings ***
Documentation    Verify shared host preparation offline without a Testflinger reservation.
Library          StableHostFixture.py
Library          OperatingSystem
Test Teardown    Remove Host Fixture

*** Test Cases ***
Three Soaks And A Preparation Retry Share One Installation
    ${marker}=    Given A Reserved Host
    When Run Host Step    prepare
    Then File Should Exist    ${marker}
    ${before}=    And Get File    ${marker}
    When Run Host Step    check
    And Host Capacity    memory=46    disk=236
    And Run Host Step    check
    And Host Capacity    memory=28    disk=152
    And Run Host Step    check
    And Run Host Step    prepare
    Then Installation Count Should Be    1
    ${after}=    And Get File    ${marker}
    And Should Be Equal    ${after}    ${before}

A Soak Cannot Prepare An Unready Host
    ${marker}=    Given A Reserved Host
    When Run Keyword And Expect Error    *Host is not prepared*    Run Host Step    check
    Then File Should Not Exist    ${marker}
    And Installation Count Should Be    0

Invalid Lease Durations Prevent Installation
    ${marker}=    Given A Reserved Host
    FOR    ${seconds}    IN    0    15000    604801
        Given Remaining Lease Seconds    ${seconds}
        When Run Keyword And Expect Error    *4h10m*    Run Host Step    prepare
        Then File Should Not Exist    ${marker}
        And Installation Count Should Be    0
    END

A Different Reservation Or Reboot Cannot Reuse Or Replace A Prepared Host
    ${marker}=    Given A Reserved Host
    And Run Host Step    prepare
    ${before}=    And Get File    ${marker}
    FOR    ${change}    IN    job    boot    expiry    version
        FOR    ${action}    IN    check    prepare
            When Run Keyword And Expect Error    *Host preparation mismatch*    Run Host Step    ${action}    ${change}
            ${after}=    Then Get File    ${marker}
            And Should Be Equal    ${after}    ${before}
            And Installation Count Should Be    1
        END
    END

An Installation Failure Leaves The Host Unready Until A Successful Retry
    ${marker}=    Given A Reserved Host
    And The First Install Fails
    When Run Keyword And Expect Error    *install failed*    Run Host Step    prepare
    Then File Should Not Exist    ${marker}
    When Run Host Step    prepare
    Then File Should Exist    ${marker}
    And Installation Count Should Be    2

Insufficient Resources For All Three Soaks Prevent Readiness
    ${marker}=    Given A Reserved Host
    FOR    ${cpus}    ${memory}    ${kvm}    IN
    ...    23    64    ${True}
    ...    24    63    ${True}
    ...    24    64    ${False}
        Given Host Capacity    threads=${cpus}    memory=${memory}    kvm=${kvm}
        When Run Keyword And Expect Error    *24 CPU threads*    Run Host Step    prepare
        Then File Should Not Exist    ${marker}
        And Installation Count Should Be    0
    END

The LXD Pool Must Have Room For Nine Guests Before Any Soak Can Start
    ${marker}=    Given A Reserved Host
    And Host Capacity    disk=319
    When Run Keyword And Expect Error    *320 GiB*    Run Host Step    prepare
    Then File Should Not Exist    ${marker}
    Given Host Capacity    disk=320
    When Run Host Step    prepare
    Then File Should Exist    ${marker}

*** Keywords ***
Installation Count Should Be
    [Arguments]    ${expected}
    ${count}=    Installation Count
    Should Be Equal As Integers    ${count}    ${expected}
