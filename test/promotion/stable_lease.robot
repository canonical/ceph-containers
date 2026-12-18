*** Settings ***
Documentation    Simulate a weekly reservation without Testflinger, SSH or registry access.
Library          StableLeaseFixture.py
Library          OperatingSystem
Test Teardown    Close Controller

*** Test Cases ***
One Dedicated Weekly Booking Serves All Three Soaks
    Given A Weekly Controller
    ${job}=    When Book Week
    ${retry}=    And Book Week
    Then Should Be Equal    ${job}    ${retry}
    When Prepare Week
    FOR    ${line}    IN    tentacle    squid    quincy
        ${launch}=    When Launch Line    ${line}
        Then Should Be Equal    ${launch}[job]    ${job}
        And Should Be Equal    ${launch}[host]    ubuntu@192.0.2.1
        And Should Be Equal    ${launch}[line]    ${line}
        And Should Contain    ${launch}[files]    test/robot/stable_host.py
        And Should Not Contain    ${launch}[files]    test/robot/provision_stable.py
        And Should Contain    ${launch}[script]    stable_host.py check
        And Should Not Contain    ${launch}[script]    apt-get
        And Should Not Contain    ${launch}[script]    snap install
    END
    ${requests}=    Then Lab Requests
    And Length Should Be    ${requests}    1
    And Should Be Equal    ${requests}[0][job_queue]    ceph-qa-1
    And Should Be Equal    ${requests}[0][provision_data][distro]    noble
    And Should Start With    ${requests}[0][tags][0]    ceph-rocks-stable-2026-12-14-
    And Should Be Equal As Integers    ${requests}[0][reserve_data][timeout]    518400

Concurrent Controllers Cannot Both Submit A Request
    Given A Weekly Controller
    And Another Controller Holds The Lock
    When Run Keyword And Expect Error    BlockingIOError:*    Book Week
    ${requests}=    Then Lab Requests
    And Should Be Empty    ${requests}

A Confirmed Preflight Outage Allows A Later Booking
    Given A Weekly Controller
    And Inject Failure    offline
    When Run Keyword And Expect Error    *No online agents*    Book Week
    ${requests}=    Then Lab Requests
    And Should Be Empty    ${requests}
    Given Inject Failure
    When Book Week
    Then Only One Request Was Sent

A Lost Submission Response Requires The Original Reservation
    Given A Weekly Controller
    And Inject Failure    timeout
    When Run Keyword And Expect Error    *timed out*    Book Week
    Then Run Keyword And Expect Error    *Unknown submission*    Book Week
    Given Inject Failure    other job
    When Run Keyword And Expect Error    *pending submission*    Recover Week
    Then Only One Request Was Sent
    Given Inject Failure
    When Recover Week
    And Prepare Week
    Then Only One Request Was Sent

A New Week Cannot Replace An Outstanding Reservation
    Given A Weekly Controller
    And Book Week
    And Advance To Next Week
    FOR    ${state}    IN    waiting    provision    reserve
        Given Set Lab State    ${state}
        When Run Keyword And Expect Error    *still outstanding*    Book Week
        Then Only One Request Was Sent
    END
    Given Set Lab State    complete
    When Book Week
    ${requests}=    Then Lab Requests
    And Length Should Be    ${requests}    2

No Handoff Until The Same Job Is Ready Before And After Setup
    ${ready}=    Given A Weekly Controller
    And Book Week
    And Set Lab State    provision
    When Run Keyword And Expect Error    *active ceph-qa-1*    Prepare Week
    Then File Should Not Exist    ${ready}
    Given Set Lab State    reserve
    And Inject Failure    lost ssh
    When Run Keyword And Expect Error    *SSH disconnected*    Prepare Week
    Then File Should Not Exist    ${ready}
    Given Inject Failure    cancel
    When Run Keyword And Expect Error    *active ceph-qa-1*    Prepare Week
    Then File Should Not Exist    ${ready}
    And Only One Request Was Sent

Detecting Cancellation Withdraws An Existing Handoff
    ${ready}=    Given A Weekly Controller
    And Book Week
    And Prepare Week
    And File Should Exist    ${ready}
    And Set Lab State    cancelled
    When Run Keyword And Expect Error    *active ceph-qa-1*    Prepare Week
    Then File Should Not Exist    ${ready}
    And Run Keyword And Expect Error    *No such file*    Launch Line    squid
    And Only One Request Was Sent

A Failed Release Cannot Replace The Host Or Block Its Siblings
    Given A Weekly Controller
    And Book Week
    And Prepare Week
    And Inject Failure    tentacle
    When Run Keyword And Expect Error    *line failed*    Launch Line    tentacle
    And Launch Line    squid
    And Launch Line    quincy
    ${runs}=    Then Soak Launches
    And Length Should Be    ${runs}    3
    And Should Be Equal    ${runs}[0][job]    ${runs}[1][job]
    And Should Be Equal    ${runs}[0][job]    ${runs}[2][job]
    And Only One Request Was Sent

A Different Week Cannot Fall Back To The Previous Host
    Given A Weekly Controller
    And Book Week
    And Prepare Week
    And Advance To Next Week
    When Run Keyword And Expect Error    *No such file*    Launch Line    tentacle
    ${runs}=    Then Soak Launches
    And Should Be Empty    ${runs}
    And Only One Request Was Sent

*** Keywords ***
Only One Request Was Sent
    ${requests}=    Lab Requests
    Length Should Be    ${requests}    1
