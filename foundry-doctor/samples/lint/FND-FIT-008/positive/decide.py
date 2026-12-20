approved = resp.output_text.strip().lower() == "yes"
if approved:
    issue_loan(applicant)
