; INV-001: _paginate returns a page of at most `limit` items, has_more is true
; exactly when items remain after the page, and every page but the last is full.
; Verified with: test "$(z3 -T:600 verification/INV-001.smt2)" = unsat   (exit 0 = proved)
;
; Model -> code (mitre_mcp/tools.py at the commit adding this file):
;   total   = len(items)                                  tools.py:231
;   limit, offset already validated: limit in [1, MAX]    validators.py:111,114 via tools.py:224
;                                    offset >= 0          validators.py:132 via tools.py:224
;   end     = min(offset + limit, total) if limit else total            tools.py:232
;   pagelen = len(items[offset:end]) if offset < total else 0           tools.py:233
;             (Python slice length: max(0, min(end,total) - min(offset,total)))
;   has_more = end < total                                              tools.py:238
; Scope: unbounded integers; no other assumptions.
(declare-const total Int)
(declare-const limit Int)
(declare-const offset Int)
(declare-const maxlimit Int)
(assert (>= total 0))
(assert (>= limit 1))
(assert (<= limit maxlimit))
(assert (>= offset 0))
(define-fun imin ((a Int) (b Int)) Int (ite (<= a b) a b))
(define-fun imax ((a Int) (b Int)) Int (ite (>= a b) a b))
(define-fun end () Int (ite (not (= limit 0)) (imin (+ offset limit) total) total))
(define-fun slicelen () Int (imax 0 (- (imin end total) (imin offset total))))
(define-fun pagelen () Int (ite (< offset total) slicelen 0))
(define-fun has_more () Bool (< end total))
(define-fun claim () Bool
  (and (<= 0 pagelen)
       (<= pagelen limit)
       (= pagelen (imax 0 (imin limit (- total offset))))
       (= has_more (< (+ offset pagelen) total))
       (=> has_more (= pagelen limit))))
(assert (not claim))
(check-sat)
