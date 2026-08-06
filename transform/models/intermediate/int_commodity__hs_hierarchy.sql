{{
    config(materialized='ephemeral')
}}

/*
    Flatten the Harmonised System code into its hierarchy levels.

    HS10 is positional: the first 2 digits are the chapter, the first 4 the
    heading, the first 6 the internationally agreed subheading, and digits 7-10
    are New Zealand's national extension. All 10 digits are always present in
    this dataset (asserted in staging), so the *code* hierarchy is balanced.

    The hierarchy is nonetheless ragged in its *labels*, and that is the real
    modelling problem here: Stats NZ ships a description only for the 10-digit
    leaf. There is no source text for the heading or subheading a leaf rolls up
    to. Three options were considered:

      1. Leave the intermediate levels unlabelled. Honest, but makes any
         drill-down report show bare numeric codes.
      2. Borrow the first leaf's description for its parent. Rejected — it
         silently presents one product's name as if it named the whole group.
      3. Derive a parent label from the shared structure of the leaf text.

    Option 3 is used. Stats NZ leaf descriptions are written head-first, with the
    heading-level concept before the first semicolon ("Horses; live, other than
    pure-bred breeding animals..."). Taking that prefix, then keeping it only
    where every leaf under the heading agrees on it, produces a heading label
    that is either correct or absent — never invented. Chapter and section names
    come from `seed_hs_chapters`, which is maintained reference data rather than
    anything inferred.
*/

with observed_codes as (

    select
        hs_code,
        hs_description,
        month_start_date
    from {{ ref('int_trade__directions_unioned') }}

),

latest_description as (

    -- A code's description text is revised occasionally; the most recent
    -- wording wins so the dimension reflects the current classification.
    select
        hs_code,
        hs_description
    from observed_codes
    qualify row_number() over (
        partition by hs_code
        order by month_start_date desc, hs_description
    ) = 1

),

levels as (

    select
        hs_code,
        hs_description,
        substr(hs_code, 1, 2) as hs_chapter_code,
        substr(hs_code, 1, 4) as hs_heading_code,
        substr(hs_code, 1, 6) as hs_subheading_code,
        -- Heading concept, head-first prefix of the leaf description.
        trim(
            case
                when position(';' in hs_description) > 0
                    then substr(hs_description, 1, position(';' in hs_description) - 1)
                else hs_description
            end
        ) as derived_heading_label
    from latest_description

),

heading_labels as (

    -- Keep the derived label only where every leaf in the heading agrees. A
    -- heading whose children disagree is left unlabelled rather than guessed.
    select
        hs_heading_code,
        case
            when count(distinct derived_heading_label) = 1
                then min(derived_heading_label)
        end as hs_heading_description
    from levels
    group by hs_heading_code

),

final as (

    select
        levels.hs_code,
        levels.hs_description,
        levels.hs_chapter_code,
        levels.hs_heading_code,
        levels.hs_subheading_code,
        heading_labels.hs_heading_description,
        chapters.chapter_description                as hs_chapter_description,
        chapters.section_code                       as hs_section_code,
        chapters.section_description                as hs_section_description
    from levels
    left join heading_labels
        on levels.hs_heading_code = heading_labels.hs_heading_code
    left join {{ ref('seed_hs_chapters') }} as chapters
        on levels.hs_chapter_code = chapters.chapter_code

)

select * from final
