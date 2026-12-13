*** Settings ***
Library    OperatingSystem

*** Keywords ***
The fixture ran the requested image
    [Arguments]    ${requested}    ${path}
    ${raw}=    Get File    ${path}
    ${record}=    Evaluate    json.loads($raw)    json
    Should Be Equal    ${record}[platform]    linux/amd64
    ${digest}=    Set Variable    ${record}[manifest_digest]
    Should Match Regexp    ${digest}    ^sha256:[a-f0-9]{64}$
    Should End With    ${record}[image]    @${digest}    The mirror digest differs from the recorded digest.
    IF    $requested
        Should Be Equal    ${record}[requested_image]    ${requested}    Unexpected requested image.
        Should End With    ${record}[source_image]    @${digest}    Source and mirror digests differ.
        IF    '@sha256:' in $requested
            Should Be Equal    ${record}[source_image]    ${requested}    Source differs from the pinned image.
        END
    ELSE
        Should Be Equal    ${record}[archive_digest]    ${digest}    The local OCI manifest changed during mirroring.
        Should Match Regexp    ${record}[sha256]    ^[a-f0-9]{64}$
    END
