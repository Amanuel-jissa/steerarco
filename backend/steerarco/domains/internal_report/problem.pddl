; Symbols require trusted tenant/root object anchors; :init never grants authority.
(define (problem internal-report-update)
  (:domain internal_report)
  (:objects write - operation report - document)
  (:init)
  (:goal (modeled.document_updated write)))
