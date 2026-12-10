# Answers to read by hand

20 answers with the verdicts of alibaba/qwen4-max. Half were picked among the answers it found fault with, so this is not a picture of how good the answers are. It is for checking the judge: read the answer against the passage and the cited excerpts and see whether you would have said the same.

## 1. table-52.228-14-151a7cd8  (glm)

**Question:** What line in the irrevocable letter of credit form specifies where to list the U.S. Government agency that will receive the payment?

**Passage**, FAR 52.228-14:

> | [Confirming Financial Institution’s Letterhead or Name and Address] ______________________________________________ |  |
> | (Date) __________________ |  |
> | Our Letter of Credit Advice Number ____________________ |  |
> | Beneficiary: _________________ [U.S. Government agency] |  |
> | Issuing Financial Institution: __________________________ |  |
> | Issuing Financial Institution’s LC No.: __________________ |  |

**Quote:** Beneficiary: _________________ [U.S. Government agency]

**Answer:** The line "To: [U.S. Government agency]" followed by "[U.S. Government agency's address]" in the issuing financial institution's ILC format specifies where to list the agency receiving payment [2].

[2] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.228-14 Irrevocable Letter of Credit

> (e) The following format shall be used by the issuing financial institution to create an ILC:
> 
> | _________________________________________________ [Issuing Financial Institution’s Letterhead orNameandAddress] |
> | Issue Date __________ |
> | Irrevocable Letter of Credit No. _______________________ |
> | Account party’s name _______________________________ |
> | Account party’s address ______________________________ |
> | For Solicitation No. _________________ (for reference only) |
> | To: [U.S. Government agency] |
> | [U.S. Government agency’s address] |

**Judge:** wrong, supported.

Passage's confirming-institution form uses "Beneficiary: ___ [U.S. Government agency]"; answer instead cites the issuing institution's "To: [U.S. Government agency]" line.

## 2. fact-22.201-9bddbeb4  (glm)

**Question:** Who is authorized to certify and revoke certification of work-release laws or regulations for government acquisitions?

**Passage**, FAR 22.201:

> (b) Department of Justice regulations authorize the Director of the Bureau of Justice Assistance to exercise the power and authority vested in the Attorney General by the Executive order to certify and to revoke the certification of work-release laws or regulations (see 28 CFR0.94-1(b)).

**Quote:** Department of Justice regulations authorize the Director of the Bureau of Justice Assistance to exercise the power and authority vested in the Attorney General by the Executive order to certify and to revoke the certification of work-release laws or regulations (see 28 CFR0.94-1(b))

**Answer:** The Director of the Bureau of Justice Assistance is authorized to certify and revoke the certification of work-release laws or regulations, per Department of Justice regulations, exercising the power vested in the Attorney General by Executive Order 11755 [1].

[1] Part 22 Application of Labor Laws to Government Acquisitions > Subpart 22.2 Convict Labor > 22.201 General

> (b) Department of Justice regulations authorize the Director of the Bureau of Justice Assistance to exercise the power and authority vested in the Attorney General by the Executive order to certify and to revoke the certification of work-release laws or regulations (see 28 CFR0.94-1(b)).

**Judge:** correct, not supported. Not backed: The Director of the Bureau of Justice Assistance is authorized to certify and revoke the certification of work-release laws or regulations, per Department of Justice regulations, exercising the power vested in the Attorney General by Executive Order 11755 [1].

Passage: DOJ regulations authorize the Director of the Bureau of Justice Assistance to certify/revoke work-release certifications under the Attorney General's Executive order authority. Answer says the same, adding EO number.

## 3. table-25.504-4-b1895555  (glm)

**Question:** What percentage of foreign content in Offer C results in it being classified as noneligible?

**Passage**, FAR 25.504-4:

> |  | Domestic + Eligible [percent] | Determination |
> | A | N/A (Both Domestic) | Domestic |
> | B | $50,500 (Offer B1) + $21,000 (Offer B3) + $10,300 (Offer B4)= $81,800. $81,800 /$91,800 (Offer B Total) = 89.1% | Eligible |
> | C | $10,200 (Offer C2) + $10,400 (Offer C4) = $20,600. $20,600/$90,800 (Offer C Total) = 22.7% | Noneligible |

**Quote:** $20,600/$90,800 (Offer C Total) = 22.7%

**Answer:** Offer C has 26.3% domestic content ($10,200/$38,800), meaning 73.7% is foreign content, and it is determined noneligible [1].

[1] Part 25 Foreign Acquisition > Subpart 25.5 Evaluating Foreign Offers-Supply Contracts > 25.504-4 Group award basis

> STEP 3: Determine if there is a foreign offer that could be treated as a domestic offer (see 25.106(b)(2) and 25.503(d)(2)).
> 
> |  | Amount of domestic content (percent) | Determination |
> | A | N/A | N/A |
> | B | $9,000 (Offer B4)/$45,500 (Offer B Total) $ = 19.8% is domestic AND $16,000 (Offer B1) + $8,500 (Offer B2) + $12,000 (Offer B3) = $36,500 $36,500/$45,500 (Offer B Total) = 80.2% can be treated as domestic 19.8% + 80.2% = 100% is domestic or can be treated as domestic | Can be treated as domestic. |
> | C | $10,200 (Offer C2)/$38,800 (Offer C Total) = 26.3% is domestic | Noneligible |

**Judge:** wrong, supported.

Passage: Offer C's domestic-plus-eligible share is 22.7% ($20,600/$90,800), i.e., 77.3% foreign, noneligible. Answer gives 26.3% domestic/73.7% foreign from a different example.

## 4. exception-30.201-4-d209f6b0  (glm)

**Question:** When is the Disclosure and Consistency of Cost Accounting Practices clause not required in a negotiated contract over $2.5 million but under $50 million?

**Passage**, FAR 30.201-4:

> (b) Disclosure and consistency of cost accounting practices.
> (1) Insert the clause at FAR 52.230-3, Disclosure and Consistency of Cost Accounting Practices, in negotiated contracts when the contract amount is over $2.5 million, but less than $50 million, and the offeror certifies it is eligible for and elects to use modified CAS coverage (see 48 CFR 9903.201-2), unless the clause prescribed in paragraph (c) of this subsection is used.
> (2) The clause at FAR 52.230-3 requires the contractor to comply with 48 CFR 9904.401, 9904.402, 9904.405, and 9904.406 to disclose (if it meets certain requirements) actual cost accounting practices, and to follow consistently its established cost accounting practices.

**Quote:** unless the clause prescribed in paragraph (c) of this subsection is used

**Answer:** The clause at FAR 52.230-3 is not required when the offeror does not certify it is eligible for and elect to use modified CAS coverage, or when the clause prescribed in paragraph (c) of 30.201-4 (FAR 52.230-4, Disclosure and Consistency of Cost Accounting Practices-Foreign Concerns) is used instead [1]. Additionally, the 52.230-4 clause for foreign concerns is not required if the contract is otherwise exempt from CAS under 48 CFR 9903.201-1 [6].

[1] Part 30 Cost Accounting Standards Administration > Subpart 30.2 CAS Program Requirements > 30.201-4 Contract clauses

> (b) Disclosure and consistency of cost accounting practices.
> 
> (1) Insert the clause at FAR 52.230-3, Disclosure and Consistency of Cost Accounting Practices, in negotiated contracts when the contract amount is over $2.5 million, but less than $50 million, and the offeror certifies it is eligible for and elects to use modified CAS coverage (see 48 CFR 9903.201-2), unless the clause prescribed in paragraph (c) of this subsection is used.
> 
> (2) The clause at FAR 52.230-3 requires the contractor to comply with 48 CFR 9904.401, 9904.402, 9904.405, and 9904.406 to disclose (if it meets certain requirements) actual cost accounting practices, and to follow consistently its established cost accounting practices.

[6] Part 30 Cost Accounting Standards Administration > Subpart 30.2 CAS Program Requirements > 30.201-4 Contract clauses

> (c) Disclosure and Consistency of Cost Accounting Practices-Foreign Concerns.
> 
> (1) The contracting officer shall insert the clause at FAR 52.230-4, Disclosure and Consistency of Cost Accounting Practices-Foreign Concerns, in negotiated contracts with foreign concerns, unless the contract is otherwise exempt from CAS (see 48 CFR 9903.201-1). Foreign concerns do not include foreign governments or their agents or instrumentalities.
> 
> (2) The clause at 52.230-4 requires the contractor to comply with 48 CFR 9904.401 and 48 CFR 9904.402 to disclose (if it meets certain requirements) actual cost accounting practices, and to follow consistently its disclosed and established cost accounting practices.

**Judge:** correct, not supported. Not backed: The clause at FAR 52.230-3 is not required when the offeror does not certify it is eligible for and elect to use modified CAS coverage, or when the clause prescribed in paragraph (c) of 30.201-4 (FAR 52.230-4, Disclosure and Consistency of Cost Accounting Practices-Foreign Concerns) is used instead [1].

Passage: clause not required when paragraph (c) clause is used. Answer says that, plus when offeror doesn't elect modified CAS coverage, and notes foreign-concern CAS exemption.

## 5. fact-52.232-3-ea959286  (glm)

**Question:** What compensation must be provided to a contractor for each day they are in a travel status away from home or regular place of employment?

**Passage**, FAR 52.232-3:

> (a) A per diem rate in lieu of subsistence for each day the Contractor is in a travel status away from home or regular place of employment in accordance with Federal Travel Regulations (41 CFR 101-7) as authorized in appropriate Travel Orders; and

**Quote:** A per diem rate in lieu of subsistence for each day the Contractor is in a travel status away from home or regular place of employment in accordance with Federal Travel Regulations (41 CFR 101-7) as authorized in appropriate Travel Orders

**Answer:** A per diem rate in lieu of subsistence for each day the Contractor is in a travel status away from home or regular place of employment, in accordance with the Federal Travel Regulations (41 CFR 101-7) as authorized in appropriate Travel Orders [1].

[1] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.232-3 Payments under Personal Services Contracts

> (a) A per diem rate in lieu of subsistence for each day the Contractor is in a travel status away from home or regular place of employment in accordance with Federal Travel Regulations (41 CFR 101-7) as authorized in appropriate Travel Orders; and

**Judge:** correct, supported.

Passage requires a per diem rate in lieu of subsistence per travel day, per Federal Travel Regulations as authorized in Travel Orders; answer states exactly that.

## 6. exception-19.203-d33f9d12  (glm)

**Question:** When can a requirement that was accepted under the SBA 8(a) Program be removed from that program?

**Passage**, FAR 19.203:

> (c) Above the simplified acquisition threshold. For acquisitions of supplies or services that have an anticipated dollar value exceeding the simplified acquisition threshold definition at 2.101, the contracting officer shall first consider an acquisition for the small business socioeconomic contracting programs (i.e., 8(a), HUBZone, SDVOSB, or WOSB programs) before considering a small business set-aside (see 19.502-2(b)). However, if a requirement has been accepted by the SBA under the 8(a) Program, it must remain in the 8(a) Program unless the SBA agrees to its release in accordance with 13 CFR parts 124, 126, 127, and 128.

**Quote:** if a requirement has been accepted by the SBA under the 8(a) Program, it must remain in the 8(a) Program unless the SBA agrees to its release in accordance with 13 CFR parts 124, 126, 127, and 128

**Answer:** A requirement accepted into the 8(a) program, including follow-on requirements, remains in the program unless SBA agrees to release it for a follow-on, non-8(a) procurement in accordance with 13 CFR 124.504(d), or there is a mandatory source [1]. Release requires a written request to the SBA Associate Administrator for Business Development addressing the agency's small disadvantaged business, HUBZone, SDVOSB, WOSB, and small business goals and whether the requirement is critical to the current 8(a) contractor's business development [2]; generally, release occurs only when the contracting activity agrees to set aside the requirement under the small business, HUBZone, SDVOSB, or WOSB programs [2]. The release requirement does not apply to task or delivery orders accepted into the 8(a) program where the basic contract was not accepted into the program [2].

[1] Part 19 Small Business Programs > Subpart 19.8 Contracting with the Small Business Administration (The 8(a) Program) > 19.815 Release and notification requirements for non-8(a) procurement

> (a) Once a requirement has been accepted by SBA into the 8(a) program, any follow-on requirements (see definition at 13 CFR 124.3) shall remain in the 8(a) program unless—
> 
> (1) SBA agrees to release the requirement from the 8(a) program for a follow-on, non-8(a) procurement in accordance with 13 CFR 124.504(d) (see paragraph (b) of this section); or
> 
> (2) There is a mandatory source (see 8.002 or 8.003; also see paragraph (f) of this section).

[2] Part 19 Small Business Programs > Subpart 19.8 Contracting with the Small Business Administration (The 8(a) Program) > 19.815 Release and notification requirements for non-8(a) procurement

> (c)
> 
> (1) The written request to the SBA Associate Administrator for Business Development shall indicate
> 
> (i) Whether the agency has achieved its small disadvantaged business goal;
> 
> (ii) Whether the agency has achieved its HUBZone, SDVOSB, WOSB, or small business goal(s); and
> 
> (iii) Whether the requirement is critical to the business development of the 8(a) contractor that is currently performing the requirement.
> 
> (2) Generally, a requirement that was previously accepted into the 8(a) program will only be released for procurements outside the 8(a) program when the contracting activity agency agrees to set aside the requirement under the small business, HUBZone, SDVOSB, or WOSB programs.
> 
> (3) The requirement that a follow-on procurement must be released from the 8(a) program in order for it to be fulfilled outside the 8(a) program does not apply to task or delivery orders offered to and accepted into the 8(a) program, where the basic contract was not accepted into the 8(a) program.

**Judge:** correct, supported.

Passage: must stay in 8(a) unless SBA agrees to release per 13 CFR parts 124, 126, 127, 128. Answer: stays unless SBA agrees to release, adding release procedures.

The passage was not among the excerpts the model was given.

## 7. definition-41.101-4a2c2a19  (glm)

**Question:** What does the term "utility service" include under the acquisition regulations?

**Passage**, FAR 41.101:

> Utility service means a service such as furnishing electricity, natural or manufactured gas, water, sewerage, thermal energy, chilled water, steam, hot water, or high temperature hot water. The application of part 41 to other services (e.g., rubbish removal, snow removal) may be appropriate when the acquisition is not subject to the 41 U.S.C. chapter 67, Service Contract Labor Standards (see 37.107).

**Quote:** Utility service means a service such as furnishing electricity, natural or manufactured gas, water, sewerage, thermal energy, chilled water, steam, hot water, or high temperature hot water

**Answer:** "Utility service" means a service such as furnishing electricity, natural or manufactured gas, water, sewerage, thermal energy, chilled water, steam, hot water, or high temperature hot water [1]. The application of part 41 to other services (e.g., rubbish removal, snow removal) may be appropriate when the acquisition is not subject to the 41 U.S.C. chapter 67, Service Contract Labor Standards [1].

[1] Part 41 Acquisition of Utility Services > Subpart 41.1 General > 41.101 Definitions

> Utility service means a service such as furnishing electricity, natural or manufactured gas, water, sewerage, thermal energy, chilled water, steam, hot water, or high temperature hot water. The application of part 41 to other services (e.g., rubbish removal, snow removal) may be appropriate when the acquisition is not subject to the 41 U.S.C. chapter 67, Service Contract Labor Standards (see 37.107).

**Judge:** correct, supported.

Passage defines utility service as furnishing electricity, gas, water, sewerage, thermal energy, chilled water, steam, hot water, high temperature hot water; answer repeats definition and part 41 extension verbatim.

## 8. fact-28.203-1-9195862c  (glm)

**Question:** What is the contracting officer's action when no individual surety for a bid guarantee is acceptable, and is SBA referral required?

**Passage**, FAR 28.203-1:

> (e)If the contracting officer determines that no individual surety in support of a bid guarantee is acceptable, the offeror utilizing the individual surety shall be rejected as nonresponsible, except as provided in 28.101-4. A finding of nonresponsibility based on unacceptability of an individual surety, need not be referred to the Small Business Administration for a Certificate of Competency. (See 19.602-1(a) and 61 Comp. Gen. 456 (1982).)

**Quote:** If the contracting officer determines that no individual surety in support of a bid guarantee is acceptable, the offeror utilizing the individual surety shall be rejected as nonresponsible, except as provided in 28.101-4. A finding of nonresponsibility based on unacceptability of an individual surety, need not be referred to the Small Business Administration for a Certificate of Competency

**Answer:** The contracting officer shall reject the offeror as nonresponsible, except as provided in 28.101-4 [1]. A finding of nonresponsibility based on unacceptability of an individual surety need not be referred to the Small Business Administration for a Certificate of Competency [1].

[1] Part 28 Bonds and Insurance > Subpart 28.2 Sureties and Other Security for Bonds > 28.203-1 Acceptability of individual sureties

> (e)If the contracting officer determines that no individual surety in support of a bid guarantee is acceptable, the offeror utilizing the individual surety shall be rejected as nonresponsible, except as provided in 28.101-4. A finding of nonresponsibility based on unacceptability of an individual surety, need not be referred to the Small Business Administration for a Certificate of Competency. (See 19.602-1(a) and 61 Comp. Gen. 456 (1982).)

**Judge:** correct, supported.

Passage: reject offeror as nonresponsible except per 28.101-4; no SBA Certificate of Competency referral needed. Answer states both identically.

## 9. fact-14.303-650c15e1  (glm)

**Question:** By what deadline must a bidder submit a modification or withdrawal for it to be accepted under a sealed bidding solicitation?

**Passage**, FAR 14.303:

> (a) Bids may be modified or withdrawn by any method authorized by the solicitation, if notice is received in the office designated in the solicitation not later than the exact time set for opening of bids. If the solicitation authorizes facsimile bids, bids may be modified or withdrawn via facsimile received at any time before the exact time set for receipt of bids, subject to the conditions specified in the provision prescribed in 14.201-6(v). Modifications received by facsimile shall be sealed in an envelope by a proper official.
> (1) The official shall–
> (i) Write on the envelope–
> (A) The date and time of receipt and by whom; and
> (B) The number of invitation for bids; and
> (ii) Sign the envelope.
> (2) No information contained in the envelope shall be disclosed before the time set for bid opening.

**Quote:** Bids may be modified or withdrawn by any method authorized by the solicitation, if notice is received in the office designated in the solicitation not later than the exact time set for opening of bids

**Answer:** A modification or withdrawal must be received in the office designated in the solicitation not later than the exact time set for opening of bids, using any method authorized by the solicitation [1]. If no time is specified in the IFB, the time for receipt is 4:30 p.m., local time, for the designated Government office on the date bids are due [2].

[1] Part 14 Sealed Bidding > Subpart 14.3 Submission of Bids > 14.303 Modification or withdrawal of bids

> (a) Bids may be modified or withdrawn by any method authorized by the solicitation, if notice is received in the office designated in the solicitation not later than the exact time set for opening of bids. If the solicitation authorizes facsimile bids, bids may be modified or withdrawn via facsimile received at any time before the exact time set for receipt of bids, subject to the conditions specified in the provision prescribed in 14.201-6(v). Modifications received by facsimile shall be sealed in an envelope by a proper official.
> 
> (1) The official shall–
> 
> (i) Write on the envelope–
> 
> (A) The date and time of receipt and by whom; and
> 
> (B) The number of invitation for bids; and
> 
> (ii) Sign the envelope.
> 
> (2) No information contained in the envelope shall be disclosed before the time set for bid opening.

[2] Part 14 Sealed Bidding > Subpart 14.3 Submission of Bids > 14.304 Submission, modification, and withdrawal of bids

> (a) Bidders are responsible for submitting bids, and any modifications or withdrawals, so as to reach the Government office designated in the invitation for bid (IFB) by the time specified in the IFB. They may use any transmission method authorized by the IFB (i.e.,regular mail, electronic commerce, or facsimile). If no time is specified in the IFB, the time for receipt is 4:30 p.m., local time, for the designated Government office on the date that bids are due.

**Judge:** correct, supported.

Passage: notice must reach the designated office not later than the exact bid-opening time, by any authorized method. Answer states this, adding the 4:30 p.m. default from 14.304.

## 10. definition-31.001-f4cb87af  (glm)

**Question:** What does "Normal cost" mean in contract cost principles?

**Passage**, FAR 31.001:

> Normal cost means the annual cost attributable, under the actuarial cost method in use, to current and future years as of a particular valuation date excluding any payment in respect of an unfunded actuarial liability.

**Quote:** Normal cost means the annual cost attributable, under the actuarial cost method in use, to current and future years as of a particular valuation date excluding any payment in respect of an unfunded actuarial liability

**Answer:** Normal cost means the annual cost attributable, under the actuarial cost method in use, to current and future years as of a particular valuation date, excluding any payment in respect of an unfunded actuarial liability [1].

[1] Part 31 Contract Cost Principles and Procedures > 31.001 Definitions

> Normal cost means the annual cost attributable, under the actuarial cost method in use, to current and future years as of a particular valuation date excluding any payment in respect of an unfunded actuarial liability.

**Judge:** correct, supported.

Passage defines normal cost as annual cost under the actuarial cost method for current and future years at a valuation date, excluding unfunded actuarial liability payments; answer repeats this verbatim.

## 11. table-25.504-4-a1336578  (glm)

**Question:** What is the price offered by vendor B for item 3?

**Passage**, FAR 25.504-4:

> | OFFERS |  |  |  |  |  |  |  |  |  |
> | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
> | Item | A |  |  | B |  |  | C |  |  |
> | 1 | DO | = | $55,000 | EL | = | $56,000 | NEL | = | $50,000 |
> | 2 | NEL | = | $13,000 | EL | = | $10,000 | EL | = | $13,000 |
> | 3 | NEL | = | $11,500 | DO | = | $12,000 | DO | = | $10,000 |
> | 4 | NEL | = | $24,000 | EL | = | $28,000 | NEL | = | $22,000 |
> | 5 | DO | = | $18,000 | NEL | = | $10,000 | DO | = | $14,000 |
> |  | $121,500 |  |  | $116,000 |  |  | $109,000 |  |  |

**Quote:** $12,000

**Answer:** $12,000 [2]

[2] Part 25 Foreign Acquisition > Subpart 25.5 Evaluating Foreign Offers-Supply Contracts > 25.504-4 Group award basis

> (c) Example 3.
> 
> | OFFERS |  |  |  |  |  |  |  |  |  |
> | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
> | Item | A |  |  | B |  |  | C |  |  |
> | 1 | DO | = | $17,800 | FO (>55%) | = | $16,000 | FO (>55%) | = | $11,200 |
> | 2 | FO (>55%) | = | $9,000 | FO (>55%) | = | $8,500 | DO | = | $10,200 |
> | 3 | FO (>55%) | = | $11,200 | FO (>55%) | = | $12,000 | FO (>55%) | = | $11,000 |
> | 4 | DO | = | $10,000 | DO | = | $9,000 | FO (>55%) | = | $6,400 |
> | Total | $48,000 |  |  | $45,500 |  |  | $38,800. |  |  |

**Judge:** correct, supported.

Passage's table lists vendor B item 3 as $12,000; answer states $12,000, matching.

The passage was not among the excerpts the model was given.

## 12. clause_selection-52.204-15  (glm)

**Question:** Which solicitation provision must be inserted to satisfy service contract reporting requirements for indefinite-delivery contracts?

**Passage**, FAR 52.204-15:

> As prescribed in 4.1705(b), insert the following clause:
> Service Contract Reporting Requirements for Indefinite-Delivery Contracts (Oct 2016)
> (a) Definitions.

**Quote:** As prescribed in 4.1705(b), insert the following clause: Service Contract Reporting Requirements for Indefinite-Delivery Contracts (Oct 2016)

**Answer:** The clause at 52.204-15, Service Contract Reporting Requirements for Indefinite-Delivery Contracts, must be inserted in solicitations and indefinite-delivery contracts for services (including construction) where one or more orders are expected to each meet or exceed the thresholds at 4.1703 [1][2]. It is not required for actions entirely funded by DoD, contracts awarded with a generic entity identifier, or classified solicitations, contracts, or orders [2].

[1] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.204-15 Service Contract Reporting Requirements for Indefinite-Delivery Contracts

> As prescribed in 4.1705(b), insert the following clause:
> 
> Service Contract Reporting Requirements for Indefinite-Delivery Contracts (Oct 2016)

[2] Part 4 Administrative and Information Matters > Subpart 4.17 Service Contracts Inventory > 4.1705 Contract clauses

> (b) The contracting officer shall insert the clause at 52.204-15, Service Contract Reporting Requirements for Indefinite-Delivery Contracts, in solicitations and indefinite-delivery contracts for services (including construction) where one or more orders issued thereunder are expected to each meet or exceed the thresholds at 4.1703. This clause is not required for actions entirely funded by DoD, contracts awarded with a generic entity identifier, or in classified solicitations, contracts, or orders.

**Judge:** correct, supported.

Passage names clause 52.204-15, Service Contract Reporting Requirements for Indefinite-Delivery Contracts; answer names it and adds insertion thresholds and exceptions from 4.1705(b).

## 13. prescription-52.242-4  (glm)

**Question:** In which solicitations or contracts must the Certification of Final Indirect Costs clause be incorporated?

**Passage**, FAR 42.703-2:

> (f) Contract clause.
> (1) Except as provided in paragraph (f)(2) of this subsection, the clause at 52.242-4, Certification of Final Indirect Costs, shall be incorporated into all solicitations and contracts which provide for establishment of final indirect cost rates.

**Quote:** the clause at 52.242-4, Certification of Final Indirect Costs, shall be incorporated into all solicitations and contracts which provide for establishment of final indirect cost rates

**Answer:** The clause at 52.242-4 shall be incorporated into all solicitations and contracts which provide for establishment of final indirect cost rates, except that the Department of Energy may provide an alternate clause in its agency supplement for its Management and Operating contracts [1].

[1] Part 42 Contract Administration and Audit Services > Subpart 42.7 Indirect Cost Rates > 42.703-2 Certificate of indirect costs

> (f) Contract clause.
> 
> (1) Except as provided in paragraph (f)(2) of this subsection, the clause at 52.242-4, Certification of Final Indirect Costs, shall be incorporated into all solicitations and contracts which provide for establishment of final indirect cost rates.
> 
> (2) The Department of Energy may provide an alternate clause in its agency supplement for its Management and Operating contracts.

**Judge:** correct, supported.

Passage: clause 52.242-4 in all solicitations/contracts providing for final indirect cost rates, except DOE alternate clause. Answer states both, matching.

## 14. clause_selection-52.211-8  (glm)

**Question:** Which solicitation provision requires the Government to specify a delivery schedule for the contract?

**Passage**, FAR 52.211-8:

> As prescribed in 11.404(a)(2), insert the following clause:
> Time of Delivery (June 1997)
> (a) The Government requires delivery to be made according to the following schedule:

**Quote:** The Government requires delivery to be made according to the following schedule

**Answer:** The provision 52.211-8, Time of Delivery, requires the Government to specify a delivery schedule, stating "The Government requires delivery to be made according to the following schedule" with a table for item number, quantity, and days after date of contract [1].

[1] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.211-8 Time of Delivery

> (a) The Government requires delivery to be made according to the following schedule:
> 
> | Required Delivery Schedule |  |  |
> | [Contracting Officer insert specific details] |  |  |
> | Item No. | Quantity | Within Days After Date of Contract |

**Judge:** correct, supported.

Passage: clause 52.211-8 Time of Delivery requires delivery per a specified schedule. Answer names 52.211-8 Time of Delivery, quotes the schedule requirement and table fields.

## 15. clause_selection-52.247-25  (glm)

**Question:** Which solicitation provision requires the government to furnish equipment, such as forklifts, with or without operators to assist with loading or unloading in transportation contracts?

**Passage**, FAR 52.247-25:

> As prescribed in 47.207-8 (a)(2)(i), insert the following clause in solicitations and contracts for transportation or for transportation-related services when the Government furnishes equipment with or without operators:
> Government-Furnished Equipment With or Without Operators (Apr 1984)
> The Government will provide ____ [insert equipment; e.g.,forklifts] with or without operators at ____ [strike out "with" or "without," as applicable, and insert origin, destination, or both] to assist in ____ [insert loading, unloading, or both], when required.

**Quote:** The Government will provide ____ [insert equipment; e.g.,forklifts] with or without operators at ____ [strike out "with" or "without," as applicable, and insert origin, destination, or both] to assist in ____ [insert loading, unloading, or both], when required

**Answer:** The clause at 52.247-25, Government-Furnished Equipment With or Without Operators (Apr 1984), is inserted in solicitations and contracts for transportation or transportation-related services when the Government furnishes equipment with or without operators [3]. It provides that the Government will furnish specified equipment (e.g., forklifts) with or without operators at the origin, destination, or both, to assist in loading, unloading, or both, when required [1]. The contracting officer must insert the kind of equipment and the locations where it will be furnished [4].

[3] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.247-25 Government-Furnished Equipment With or Without Operators

> As prescribed in 47.207-8 (a)(2)(i), insert the following clause in solicitations and contracts for transportation or for transportation-related services when the Government furnishes equipment with or without operators:
> 
> Government-Furnished Equipment With or Without Operators (Apr 1984)

[1] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.247-25 Government-Furnished Equipment With or Without Operators

> The Government will provide ____ [insert equipment; e.g.,forklifts] with or without operators at ____ [strike out "with" or "without," as applicable, and insert origin, destination, or both] to assist in ____ [insert loading, unloading, or both], when required.
> 
> (End of clause)

[4] Part 47 Transportation > Subpart 47.2 Contracts for Transportation or for Transportation-Related Services > 47.207-8 Government responsibilities

> (a) The contracting officer shall state clearly the Government’s responsibilities that have a direct bearing on the contractor’s performance under the contract; e.g., the Government’s responsibility to notify the contractor in advance when hazardous materials are included in a shipment.
> 
> (1) Advance notification. The contracting officer shall insert the clause at 52.247-24, Advance Notification by the Government, when the Government is responsible for notifying the contractor of specific service times or unusual shipments.
> 
> (2) Government equipment with or without operators.
> 
> (i) The contracting officer shall insert the clause at 52.247-25, Government-Furnished Equipment With or Without Operators, when the Government furnishes equipment with or without operators.
> 
> (ii) Insert the kind of equipment and the locations where the equipment will be furnished.
> 
> (3) Direction and marking. The contracting officer shall insert the clause at 52.247-26, Government Direction and Marking, when office relocations are involved.

**Judge:** correct, supported.

Passage names clause 52.247-25, Government-Furnished Equipment With or Without Operators, for transportation contracts; answer names it and describes its fill-in terms and prescription.

## 16. clause_selection-52.203-5  (glm)

**Question:** Which solicitation provision requires the contractor to warrant that no contingent-fee arrangements were used to obtain the contract and defines a "bona fide agency"?

**Passage**, FAR 52.203-5:

> As prescribed in 3.404, insert the following clause:
> Covenant Against Contingent Fees (May 2014)
> (a) The Contractor warrants that no person or agency has been employed or retained to solicit or obtain this contract upon an agreement or understanding for a contingent fee, except a bona fide employee or agency. For breach or violation of this warranty, the Government shall have the right to annul this contract without liability or, to deduct from the contract price or consideration, or otherwise recover, the full amount of the contingent fee.
> (b) "Bona fide agency," as used in this clause, means an established commercial or selling agency, maintained by a contractor for the purpose of securing business, that neither exerts nor proposes to exert improper influence to solicit or obtain Government contracts nor holds itself out as being able to obtain any Government contract or contracts through improper influence.

**Quote:** The Contractor warrants that no person or agency has been employed or retained to solicit or obtain this contract upon an agreement or understanding for a contingent fee, except a bona fide employee or agency

**Answer:** The clause at 52.203-5, Covenant Against Contingent Fees, contains the warranty that no person or agency has been employed or retained to solicit or obtain the contract for a contingent fee, except a bona fide employee or agency [2], and it defines "bona fide agency" as an established commercial or selling agency maintained to secure business that neither exerts nor proposes to exert improper influence nor holds itself out as able to obtain Government contracts through improper influence [1].

[2] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.203-5 Covenant Against Contingent Fees

> (a) The Contractor warrants that no person or agency has been employed or retained to solicit or obtain this contract upon an agreement or understanding for a contingent fee, except a bona fide employee or agency. For breach or violation of this warranty, the Government shall have the right to annul this contract without liability or, to deduct from the contract price or consideration, or otherwise recover, the full amount of the contingent fee.

[1] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.203-5 Covenant Against Contingent Fees

> (b) "Bona fide agency," as used in this clause, means an established commercial or selling agency, maintained by a contractor for the purpose of securing business, that neither exerts nor proposes to exert improper influence to solicit or obtain Government contracts nor holds itself out as being able to obtain any Government contract or contracts through improper influence.

**Judge:** correct, supported.

Passage identifies 52.203-5 Covenant Against Contingent Fees with the contingent-fee warranty and bona fide agency definition; answer names that clause and restates both accurately.

## 17. fact-45.602-1-84ff2538  (glm)

**Question:** Under what circumstances should a plant clearance officer approve a contractor's request to remove Government property from an inventory schedule?

**Passage**, FAR 45.602-1:

> (c) The contractor may request the plant clearance officer’s approval to remove the Government property from an inventory schedule.
> (1) Plant clearance officers should approve removal of Government property from an inventory schedule when-
> (i) The contractor wishes to purchase a contractor-acquired or contractor-produced item at unit acquisition cost and credit the contract;
> (ii) The contractor is able to return unused property to the supplier at fair market value and credit the contract (less, if applicable, a reasonable restocking fee that is consistent with the supplier’s customary practices);
> (iii) The Government has authorized the contractor to use the property on another Government contract; or
> (iv) The contractor has requested continued use of the Government property, and the contracting officer has authorized its retention and further use.
> (2) If the screening process (see 45.602-3) has not begun, the plant clearance officer shall adjust the schedule or return the schedule to the contractor for correction. If screening has begun, the plant clearance officer shall promptly notify the activity performing the screening that the items should be removed from the screening process.

**Quote:** Plant clearance officers should approve removal of Government property from an inventory schedule when- (i) The contractor wishes to purchase a contractor-acquired or contractor-produced item at unit acquisition cost and credit the contract; (ii) The contractor is able to return unused property to the supplier at fair market value and credit the contract (less, if applicable, a reasonable restocking fee that is consistent with the supplier’s customary practices); (iii) The Government has authorized the contractor to use the property on another Government contract; or (iv) The contractor has requested continued use of the Government property, and the contracting officer has authorized its retention and further use

**Answer:** A plant clearance officer should approve removal when: (i) the contractor wishes to purchase a contractor-acquired or contractor-produced item at unit acquisition cost and credit the contract; (ii) the contractor can return unused property to the supplier at fair market value and credit the contract (less, if applicable, a reasonable restocking fee consistent with the supplier's customary practices); (iii) the Government has authorized use of the property on another Government contract; or (iv) the contractor has requested continued use and the contracting officer has authorized its retention and further use [1].

[1] Part 45 Government Property > Subpart 45.6 Reporting, Reutilization, and Disposal > 45.602-1 Inventory disposal schedules

> (c) The contractor may request the plant clearance officer’s approval to remove the Government property from an inventory schedule.
> 
> (1) Plant clearance officers should approve removal of Government property from an inventory schedule when-
> 
> (i) The contractor wishes to purchase a contractor-acquired or contractor-produced item at unit acquisition cost and credit the contract;
> 
> (ii) The contractor is able to return unused property to the supplier at fair market value and credit the contract (less, if applicable, a reasonable restocking fee that is consistent with the supplier’s customary practices);
> 
> (iii) The Government has authorized the contractor to use the property on another Government contract; or
> 
> (iv) The contractor has requested continued use of the Government property, and the contracting officer has authorized its retention and further use.
> 
> (2) If the screening process (see 45.602-3) has not begun, the plant clearance officer shall adjust the schedule or return the schedule to the contractor for correction. If screening has begun, the plant clearance officer shall promptly notify the activity performing the screening that the items should be removed from the screening process.

**Judge:** correct, supported.

Passage lists four approval circumstances; answer restates all four accurately with the restocking-fee and contracting-officer conditions.

## 18. fact-34.201-c09b0ee1  (glm)

**Question:** What must an offeror submit if it proposes to use a system that is not yet compliant with the EIA-748 Earned Value Management standards?

**Passage**, FAR 34.201:

> (b) If the offeror proposes to use a system that has not been determined to be in compliance with the Electronic Industries Alliance Standard 748 (EIA-748), the offeror shall submit a comprehensive plan for compliance with these EVMS standards. Offerors shall not be eliminated from consideration for contract award because they do not have an EVMS that complies with these standards.

**Quote:** If the offeror proposes to use a system that has not been determined to be in compliance with the Electronic Industries Alliance Standard 748 (EIA-748), the offeror shall submit a comprehensive plan for compliance with these EVMS standards

**Answer:** The offeror must submit a comprehensive plan for compliance with the EVMS standards/guidelines [1][2][3]. The plan must describe the EVMS the offeror intends to use, distinguish between the existing management system and proposed modifications, describe the system's application in terms of the EVMS guidelines, describe the proposed procedure for administering the guidelines as applied to subcontractors, and provide documentation of any third-party or self-evaluation of the system's compliance [2][3]. The offeror must provide information and assistance as required by the Contracting Officer to support review of the plan, the Government will review and approve the plan before contract award, and the plan must provide milestones indicating when the offeror anticipates the system will be compliant with the EIA-748 guidelines [2][3]. Offerors shall not be eliminated from consideration for contract award because they do not have a compliant EVMS [1].

[1] Part 34 Major System Acquisition > Subpart 34.2 Earned Value Management System > 34.201 Policy

> (b) If the offeror proposes to use a system that has not been determined to be in compliance with the Electronic Industries Alliance Standard 748 (EIA-748), the offeror shall submit a comprehensive plan for compliance with these EVMS standards. Offerors shall not be eliminated from consideration for contract award because they do not have an EVMS that complies with these standards.

[2] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.234-3 Notice of Earned Value Management System-Post Award Postaward Integrated Baseline Review

> (b) If the offeror proposes to use a system that has not been determined to be in compliance with the requirements of paragraph (a) of this provision, the offeror shall submit a comprehensive plan for compliance with the EVMS guidelines.
> 
> (1) The plan shall-
> 
> (i) Describe the EVMS the offeror intends to use in performance of the contracts;
> 
> (ii) Distinguish between the offeror’s existing management system and modifications proposed to meet the guidelines;
> 
> (iii) Describe the management system and its application in terms of the EVMS guidelines;
> 
> (iv) Describe the proposed procedure for administration of the guidelines, as applied to subcontractors; and
> 
> (v) Provide documentation describing the process and results of any third-party or self-evaluation of the system’s compliance with the EVMS guidelines.
> 
> (2) The offeror shall provide information and assistance as required by the Contracting Officer to support review of the plan
> 
> (3) The Government will review and approve the offeror’s plan for an EVMS before contract award.
> 
> (4) The offeror’s EVMS plan must provide milestones that indicate when the offeror anticipates that the EVM system will be compliant with the EIA-748 guidelines.

[3] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.234-2 Notice of Earned Value Management System-Preaward Integrated Baseline Review

> (b) If the offeror proposes to use a system that has not been determined to be in compliance with the requirements of paragraph (a) of this provision, the offeror shall submit a comprehensive plan for compliance with the EVMS guidelines.
> 
> (1) The plan shall-
> 
> (i) (i) Describe the EVMS the offeror intends to use in performance of the contracts;
> 
> (ii) Distinguish between the offeror’s existing management system and modifications proposed to meet the guidelines;
> 
> (iii) (iii) Describe the management system and its application in terms of the EVMS guidelines;
> 
> (iv) (iv) Describe the proposed procedure for administration of the guidelines, as applied to subcontractors; and
> 
> (v) (v) Provide documentation describing the process and results of any third-party or self-evaluation of the system’s compliance with the EVMS guidelines.
> 
> (2) The offeror shall provide information and assistance as required by the Contracting Officer to support review of the plan.
> 
> (3) The Government will review and approve the offeror’s plan for an EVMS before contract award.
> 
> (4) The offeror’s EVMS plan must provide milestones that indicate when the offeror anticipates that the EVM system will be compliant with the EIA-748 guidelines.

**Judge:** correct, supported.

Passage requires a comprehensive plan for compliance with EVMS standards and no elimination from award consideration; answer states both, adding plan contents from cited provisions.

## 19. fact-52.213-1-6fdcce8e  (glm)

**Question:** If the government instructs within 180 days after title vests, what must the contractor do with supplies that are lost, damaged, or non-conforming?

**Passage**, FAR 52.213-1:

> (b) Responsibility for supplies.
> (1) Titleto the supplies passes to the Government upon delivery to-
> (i) A post office or common carrier for shipment to the specific destination; or
> (ii) The point of first receipt by the Government, if shipment is by means other than Postal Service or common carrier.
> (2) Notwithstanding any other provision of the contract, order, or blanket purchase agreement, the Contractor shall-
> (i) Assume all responsibility and risk of loss for supplies not received at destination, damaged in transit, or not conforming to purchase requirements; and
> (ii) Replace, repair, or correct those supplies promptly at the Contractor’s expense, if instructed to do so by the Contracting Officer within 180 days from the date title to the supplies vests in the Government.

**Quote:** Replace, repair, or correct those supplies promptly at the Contractor’s expense, if instructed to do so by the Contracting Officer within 180 days from the date title to the supplies vests in the Government

**Answer:** The contractor must replace, repair, or correct those supplies promptly at the Contractor's expense, if instructed by the Contracting Officer within 180 days from the date title vests [1].

[1] Part 52 Solicitation Provisions and Contract Clauses > Subpart 52.2 Text of Provisions and Clauses > 52.213-1 Fast Payment Procedure

> (b) Responsibility for supplies.
> 
> (1) Titleto the supplies passes to the Government upon delivery to-
> 
> (i) A post office or common carrier for shipment to the specific destination; or
> 
> (ii) The point of first receipt by the Government, if shipment is by means other than Postal Service or common carrier.
> 
> (2) Notwithstanding any other provision of the contract, order, or blanket purchase agreement, the Contractor shall-
> 
> (i) Assume all responsibility and risk of loss for supplies not received at destination, damaged in transit, or not conforming to purchase requirements; and
> 
> (ii) Replace, repair, or correct those supplies promptly at the Contractor’s expense, if instructed to do so by the Contracting Officer within 180 days from the date title to the supplies vests in the Government.

**Judge:** correct, supported.

Passage requires prompt replacement, repair, or correction at contractor's expense when instructed within 180 days of title vesting; answer states exactly that.

## 20. fact-47.403-1-28e3ed22  (glm)

**Question:** When does the FAR state that U.S.-flag air carrier service is still considered available despite cheaper or more convenient foreign-flag options?

**Passage**, FAR 47.403-1:

> (b) U.S.-flag air carrier service is considered available even though-
> (1) Comparable or a different kind of service can be provided at less cost by a foreign-flag air carrier;
> (2) Foreign-flag air carrier service is preferred by, or is more convenient for, the agency or traveler; or
> (3) Service by a foreign-flag air carrier can be paid for in excess foreign currency (unless U.S.-flag air carriers decline to accept excess or near excess foreign currencies for transportation payable only out of such monies).

**Quote:** U.S.-flag air carrier service is considered available even though- (1) Comparable or a different kind of service can be provided at less cost by a foreign-flag air carrier; (2) Foreign-flag air carrier service is preferred by, or is more convenient for, the agency or traveler; or (3) Service by a foreign-flag air carrier can be paid for in excess foreign currency (unless U.S.-flag air carriers decline to accept excess or near excess foreign currencies for transportation payable only out of such monies)

**Answer:** U.S.-flag air carrier service is considered available even though comparable or different service can be provided at less cost by a foreign-flag air carrier, foreign-flag service is preferred by or more convenient for the agency or traveler, or foreign-flag service can be paid for in excess foreign currency (unless U.S.-flag carriers decline to accept such currencies for transportation payable only out of such monies) [1].

[1] Part 47 Transportation > Subpart 47.4 Air Transportation by U.S.-Flag Carriers > 47.403-1 Availability and unavailability of U.S.-flag air carrier service

> (b) U.S.-flag air carrier service is considered available even though-
> 
> (1) Comparable or a different kind of service can be provided at less cost by a foreign-flag air carrier;
> 
> (2) Foreign-flag air carrier service is preferred by, or is more convenient for, the agency or traveler; or
> 
> (3) Service by a foreign-flag air carrier can be paid for in excess foreign currency (unless U.S.-flag air carriers decline to accept excess or near excess foreign currencies for transportation payable only out of such monies).

**Judge:** correct, supported.

Passage lists three situations (cheaper foreign service, agency/traveler preference or convenience, payment in excess foreign currency with exception); answer restates all three including the exception.
