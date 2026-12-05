; INV-002: a paged tool called with limit=None and offset=0 never fails
; validation once mitre_mcp.config imported, i.e. Config.validate() guarantees
; validate_limit(DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE) and validate_offset(0) pass.
; Verified with: test "$(z3 -T:600 verification/INV-002.smt2)" = unsat   (exit 0 = proved)
;
; Model -> code:
;   validate() exits unless 1 <= DEFAULT <= MAX     config.py:132 (runs at import, config.py end)
;   _resolve_paging: limit None -> DEFAULT          tools.py:220-224
;   validate_limit raises if limit < 1              validators.py:111
;   validate_limit raises if limit > max_limit      validators.py:114
;   validate_offset raises if offset < 0            validators.py:132
; Scope: unbounded integers for DEFAULT/MAX; assumes Config is not reassigned after import.
(declare-const default Int)
(declare-const maxp Int)
(define-fun validate_passes () Bool (not (or (< default 1) (> default maxp))))
(define-fun limit_ok () Bool (and (not (< default 1)) (not (> default maxp))))
(define-fun offset_ok () Bool (not (< 0 0)))
(assert validate_passes)
(assert (not (and limit_ok offset_ok)))
(check-sat)
