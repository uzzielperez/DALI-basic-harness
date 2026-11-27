# report-loop

Generates an artifact (report, note, summary) then gates its *shape*, not its
prose: required sections present, no placeholder tokens (`TODO`/`TBD`), no
invented references. The generator lives on the EXECUTE side; the gates here are
deterministic. Negative control: placeholder tokens must be absent.
