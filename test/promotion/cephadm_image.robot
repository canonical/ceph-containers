*** Settings ***
Documentation    Exercise the live Cephadm image assertion against disposable fixture records.
Resource         ../robot/cephadm_image.resource
Library          Collections

*** Test Cases ***
Matching Source And Mirror Digests Confirm The Pinned Image
    Given the fixture mirrored the pinned Ceph image
    When Robot checks the recorded images
    Then the image check passes

A Changed Source Or Mirror Fails The Image Check
    FOR    ${field}    ${value}    IN
    ...    requested_image    ghcr.io/canonical/ceph:edge
    ...    source_image       example.org/other@${DIGEST}
    ...    image              localhost:5000/ceph@${OTHER}
    ...    manifest_digest    ${OTHER}
    ...    platform           linux/arm64
        Given the fixture mirrored the pinned Ceph image
        And Set To Dictionary    ${record}    ${field}    ${value}
        When Robot checks the recorded images
        Then the image check fails
    END

The Archive Checksum And Manifest Digest Identify Different Objects
    Given the fixture mirrored a local ROCK
    When Robot checks the recorded images    ${EMPTY}
    Then the image check passes

An Archive Does Not Qualify When The Mirrored Manifest Changes
    FOR    ${field}    ${value}    IN
    ...    archive_digest    ${OTHER}
    ...    sha256            missing
        Given the fixture mirrored a local ROCK
        And Set To Dictionary    ${record}    ${field}    ${value}
        When Robot checks the recorded images    ${EMPTY}
        Then the image check fails
    END

*** Variables ***
${DIGEST}    sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
${OTHER}     sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
${PIN}       ghcr.io/canonical/ceph@${DIGEST}

*** Keywords ***
The fixture mirrored the pinned Ceph image
    ${record}=    Create Dictionary    requested_image=${PIN}    source_image=${PIN}
    ...    image=localhost:5000/ceph@${DIGEST}    manifest_digest=${DIGEST}    platform=linux/amd64
    VAR    ${record}    ${record}    scope=TEST

The fixture mirrored a local ROCK
    ${record}=    Create Dictionary    rock=candidate.rock    archive_digest=${DIGEST}    sha256=${OTHER}[7:]
    ...    image=localhost:5000/ceph@${DIGEST}    manifest_digest=${DIGEST}    platform=linux/amd64
    VAR    ${record}    ${record}    scope=TEST

Robot checks the recorded images
    [Arguments]    ${requested}=${PIN}
    ${json}=    Evaluate    json.dumps($record)    json
    ${file}=    Set Variable    ${OUTPUT DIR}/cephadm-fixture.json
    Create File    ${file}    ${json}
    ${status}    ${message}=    Run Keyword And Ignore Error    The fixture ran the requested image    ${requested}    ${file}
    VAR    ${status}    ${status}    scope=TEST
    VAR    ${message}    ${message}    scope=TEST

The image check passes
    Should Be Equal    ${status}    PASS    ${message}

The image check fails
    Should Be Equal    ${status}    FAIL    A mismatched image was accepted.
