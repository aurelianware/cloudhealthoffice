/**
 * State-specific context for the generated appeals reference pages.
 *
 * The rule packs hold the clocks the product enforces. This file holds what a
 * reader needs around those clocks that the product does not enforce: who hears
 * the State fair hearing, what comes after it, how continuation of benefits
 * works in practice, and the State's notable rules. It is site content only, so
 * it lives here and never in src/services.
 *
 * Every item carries at least one source key. A key is looked up in this
 * State's `sources` first, then in the rule pack's sources, and every source
 * used is added to the page's Sources list. Only write a fact here after
 * reading it on the official page or rule it cites.
 *
 * Keyed by page slug. States without an entry render exactly as before.
 */
export default {
  colorado: {
    modified: '2026-12-23',
    checkedOn: '2026-12-22',
    title: 'Colorado Medicaid Appeals &amp; State Fair Hearings: Plan Timeframes (2026) | Cloud Health Office',
    description:
      'Health First Colorado members appeal to their plan within 60 days; the plan decides in 10 working days. An Office of Administrative Courts judge hears the fair hearing and HCPF issues the final decision. Every value cited.',
    glance:
      'An administrative law judge at the Office of Administrative Courts hears the fair hearing, and HCPF\u2019s Office of Appeals issues the final agency decision.',
    sources: {
      'hcpf-appeals': { citation: 'HCPF: Appeals (if you disagree with a health coverage decision)', url: 'https://hcpf.colorado.gov/appeals' },
      'hcpf-acc3': { citation: 'HCPF: Accountable Care Collaborative Phase III', url: 'https://hcpf.colorado.gov/accphaseIII' },
    },
    section: {
      id: 'how-colorado-works',
      title: 'How the Colorado process works',
      intro: [
        {
          text: 'Health First Colorado is Colorado\u2019s Medicaid program, run by the Department of Health Care Policy and Financing (HCPF). Since July 1, 2025, Phase III of the Accountable Care Collaborative has split the State into four regions, each with one Regional Accountable Entity (RAE): Rocky Mountain Health Plans (Region 1), Northeast Health Partners (Region 2), Colorado Community Health Alliance (Region 3) and Colorado Access (Region 4).',
          src: ['hcpf-acc3'],
        },
        {
          text: 'Appeals of a RAE or managed care plan decision, including Elevate Medicaid Choice (formerly Denver Health), follow 10 CCR 2505-10 \u00a78.209. A member appeals to the plan first and can then ask for a State fair hearing.',
          src: ['ccr-8-209', 'hcpf-appeals'],
        },
      ],
      items: [
        {
          lead: 'Who hears it',
          text: 'An administrative law judge at the Colorado Office of Administrative Courts (OAC) hears the fair hearing. The judge\u2019s first ruling, the Notice of Initial Decision, usually comes within 20 days and is not final.',
          src: ['hcpf-appeals'],
        },
        {
          lead: 'Exceptions and the final decision',
          text: 'Either side can file written exceptions with HCPF\u2019s Office of Appeals within 18 days of getting the Initial Decision, including the plan when the judge rules for the member. The Office of Appeals then issues the Final Agency Decision. After that, the member can ask the Office of Appeals to reconsider or seek judicial review in State district court.',
          src: ['hcpf-appeals'],
        },
        {
          lead: 'Expedited hearings',
          text: 'HCPF\u2019s Office of Appeals decides within 1 business day whether to accept an expedited hearing request. An accepted hearing is held by phone or video within a few days.',
          src: ['hcpf-appeals'],
        },
        {
          lead: 'The 120-day hearing window',
          text: '\u00a78.209.4.N gives the member 120 calendar days from the plan\u2019s appeal decision to ask for a fair hearing, and HCPF\u2019s appeals page also says the OAC must receive the request within 120 days of the health plan\u2019s final decision. The Health First Colorado member page gives 60 days from the Notice of Action, so that reading is kept under \u201cWhere the sources disagree\u201d below.',
          src: ['ccr-8-209', 'hcpf-appeals', 'hfc-appeals'],
        },
        {
          lead: 'Keeping services',
          text: 'Services continue during the plan appeal only if the member asks within 10 calendar days of the notice, or by the date the change takes effect if that is later, and files the appeal within 60 days. To keep them through the fair hearing, the member must ask for the hearing and for continuation within 10 calendar days of the plan\u2019s adverse decision.',
          src: ['ccr-8-209', 'hfc-appeals'],
        },
        {
          lead: 'Cost if the plan wins',
          text: 'If the final decision upholds the plan, the plan may recover the cost of services given only because benefits continued, and its appeal notice must warn the member of that.',
          src: ['ccr-8-209'],
        },
        {
          lead: 'Members with a disability',
          text: 'For a member with a disability, when the medical necessity of a requested procedure has not been established, the plan must consult the requesting physician in person or by telephone before a final determination.',
          src: ['ccr-8-209'],
        },
        {
          lead: 'Ombudsman',
          text: 'A Managed Care Ombudsman under contract with HCPF helps members with grievances and appeals and can act as their representative, but not at a State fair hearing.',
          src: ['ccr-8-209', 'hfc-appeals'],
        },
        {
          lead: 'Grievances that stay open',
          text: 'A member who is unhappy with the plan\u2019s grievance resolution, or whose grievance is still open after 90 days and any approved extension, can take it to HCPF, and HCPF\u2019s resolution is final.',
          src: ['ccr-8-209'],
        },
        {
          lead: 'Records',
          text: 'Plans and the Ombudsman keep grievance and appeal records for 10 years from the date of the initial grievance or appeal.',
          src: ['ccr-8-209'],
        },
      ],
    },
    cho: 'In the Colorado pack, the plan\u2019s appeal acknowledgement and resolution clocks count working days and the grievance acknowledgement counts business days, so the deadlines Cloud Health Office sets skip weekends rather than counting calendar days.',
    related: [
      { slug: 'arizona', key: 'Arizona', title: 'Arizona AHCCCS Complete Care', text: 'Member appeals, State fair hearings, provider disputes and recoupment for a neighboring State.' },
    ],
  },

  ohio: {
    modified: '2026-12-23',
    checkedOn: '2026-12-22',
    title: 'Ohio Medicaid Managed Care Appeals &amp; State Hearings: Timeframes (2026) | Cloud Health Office',
    description:
      'Ohio Medicaid members appeal to their plan within 60 days; the plan decides in 15 days. ODJFS\u2019s Bureau of State Hearings holds the State hearing, requested within 90 days, and benefits continue if the member appeals within 15 days. Every value cited.',
    glance:
      'State hearings are held by the Ohio Department of Job and Family Services\u2019 Bureau of State Hearings, and a member who loses there has 15 days to ask for an administrative appeal.',
    sources: {
      'oac-5101-6-8-01': { citation: 'Ohio Admin. Code 5101:6-8-01', url: 'https://codes.ohio.gov/ohio-administrative-code/rule-5101:6-8-01' },
      'cfr-431-211': { citation: '42 CFR 431.211', url: 'https://www.ecfr.gov/current/title-42/section-431.211' },
      'odm-spbm': { citation: 'ODM: About the SPBM', url: 'https://managedcare.medicaid.ohio.gov/managed-care/single-pharmacy-benefit-manager' },
    },
    section: {
      id: 'how-ohio-works',
      title: 'How the Ohio process works',
      intro: [
        {
          text: 'The Ohio Department of Medicaid (ODM) runs managed care through its Next Generation program. Ohio Admin. Code 5160-26-08.4, in effect since January 1, 2023, sets the appeal and grievance system for the managed care organizations (MCOs). MyCare Ohio plans follow a separate rule.',
          src: ['oac-5160-26-08-4'],
        },
        {
          text: 'The same rule binds the single pharmacy benefit manager (SPBM), which ODM contracted to Gainwell Technologies to run pharmacy benefits for managed care members. A pharmacy denial gets the same notice, appeal and State hearing rights as a medical one.',
          src: ['oac-5160-26-08-4', 'odm-spbm'],
        },
      ],
      items: [
        {
          lead: 'Longer advance notice',
          text: 'Before reducing, suspending or ending a service, the plan must send its notice at least 15 calendar days ahead, or 5 days where probable recipient fraud has been verified. The federal minimum is 10 days.',
          src: ['oac-5160-26-08-4', 'cfr-431-211'],
        },
        {
          lead: 'Missed authorization deadlines',
          text: 'An authorization decision not made on time counts as an adverse benefit determination, and the plan must send the notice on the day the deadline passes.',
          src: ['oac-5160-26-08-4'],
        },
        {
          lead: 'Who holds the hearing',
          text: 'State hearings are held by the Ohio Department of Job and Family Services (ODJFS) Bureau of State Hearings, not by ODM. The member asks within 90 calendar days of the plan\u2019s appeal decision, through the bureau or the county department of job and family services.',
          src: ['oac-5160-26-08-4'],
        },
        {
          lead: 'The plan\u2019s part in the hearing',
          text: 'The plan files an Appeal Summary (ODM 01959) at least 3 business days before the hearing, takes part in person or by phone, and must carry out the hearing decision.',
          src: ['oac-5160-26-08-4'],
        },
        {
          lead: 'Keeping services',
          text: 'Benefits continue when the member appeals within 15 days of the notice, and the plan must continue or reinstate them when the State hearing request arrives within 15 days of the appeal decision. If the action is upheld, ODM may let the plan recover the cost of services given during the appeal.',
          src: ['oac-5160-26-08-4'],
        },
        {
          lead: 'Coordinated Services Program',
          text: 'Members enrolled in the Coordinated Services Program can ask for a State hearing without appealing to the plan first.',
          src: ['oac-5160-26-08-4'],
        },
        {
          lead: 'Administrative appeal',
          text: 'A member who disagrees with the hearing decision can ask the Bureau of State Hearings for an administrative appeal within 15 calendar days of the decision, and the decision on it is due within 15 calendar days of the request. The plan cannot request one, and filing does not by itself put the hearing decision on hold.',
          src: ['oac-5101-6-8-01'],
        },
        {
          lead: 'Expedited appeals',
          text: 'The plan decides within one business day whether to expedite an appeal. If it declines, the appeal moves to the 15-day standard clock and the member gets written notice of the reason within 2 calendar days.',
          src: ['oac-5160-26-08-4'],
        },
      ],
    },
    cho: 'In the Ohio pack, a plan extension is flagged as needing ODM approval before the deadline, and grievances run on three separate clocks: access to services, claims and everything else.',
    related: [
      { slug: 'michigan', key: 'Michigan', title: 'Michigan Medicaid Health Plans', text: 'Member appeals, State fair hearings, provider disputes and recoupment for a neighboring State.' },
    ],
  },
};
