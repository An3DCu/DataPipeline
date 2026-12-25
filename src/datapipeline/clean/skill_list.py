r"""The 75 skills and the spellings that count for each.

A spelling is a regular expression. \w* at its end allows any ending. A skill marked `exact`
counts only with its usual capitals. Its lowercase form is often an ordinary word.
"""

from typing import NamedTuple

SOFTWARE = "software"
LICENSE = "license"


class Skill(NamedTuple):
    name: str
    kind: str
    spellings: str
    exact: bool = False


SKILLS = (
    Skill(
        "Driving license",
        LICENSE,
        r"driver'?s? licen[cs]e|driving licen[cs]e|f[üu]hrerschein\w*|permis b|permis de conduire"
        r"|rijbewijs|prawo jazdy|patente b|patente di guida|cdl",
    ),
    Skill(
        "Forklift",
        LICENSE,
        r"forklift|gabelstapler\w*|staplerschein|staplerfahrer\w*|heftruck\w*"
        r"|w[óo]zk\w+ wid[łl]ow\w+|carrellist\w+|muletto|cariste\w*|caces",
    ),
    Skill(
        "Welding",
        LICENSE,
        r"weld(?:er|ing)|schwei(?:ß|ss?)er\w*|schwei(?:ß|ss?)en|soudeur\w*|soudure|lasser"
        r"|spawacz\w*|saldator\w*",
    ),
    Skill("First aid", LICENSE, r"first aid|erste hilfe|ehbo|primo soccorso"),
    Skill("CNC", LICENSE, r"cnc"),
    Skill("PLC", LICENSE, r"PLC|SPS[- ](?:Programm\w+|Technik\w*)|S7|TIA Portal", exact=True),
    Skill("Python", SOFTWARE, r"python"),
    Skill("Java", SOFTWARE, r"java"),
    Skill("JavaScript", SOFTWARE, r"java ?script"),
    Skill("TypeScript", SOFTWARE, r"typescript"),
    Skill("C#", SOFTWARE, r"c#|csharp"),
    Skill("C++", SOFTWARE, r"c\+\+"),
    Skill("PHP", SOFTWARE, r"php"),
    Skill("Ruby", SOFTWARE, r"ruby"),
    Skill("Kotlin", SOFTWARE, r"kotlin"),
    Skill("Scala", SOFTWARE, r"Scala", exact=True),
    Skill(
        "Go",
        SOFTWARE,
        r"Golang|Go(?= ?[Dd]evelop| ?\(Golang)|(?<=in )Go(?=[ ,.]*(?:oder|or|und|and) )"
        r"|(?<=[+#], )Go",
        exact=True,
    ),
    Skill("Rust", SOFTWARE, r"Rust", exact=True),
    Skill("SQL", SOFTWARE, r"sql"),
    Skill("HTML", SOFTWARE, r"html5?"),
    Skill("CSS", SOFTWARE, r"css3?"),
    Skill(".NET", SOFTWARE, r"\.net|dotnet"),
    Skill("Node.js", SOFTWARE, r"node\.?js"),
    Skill("React", SOFTWARE, r"React(?:\.?js| Native)?(?! to)", exact=True),
    Skill("Angular", SOFTWARE, r"angular(?:js)?"),
    Skill("Vue", SOFTWARE, r"vue\.?js|Vue(?= ?[,/.]| und| and| \d)"),
    Skill("Spring", SOFTWARE, r"Spring[ -]?Boot|Spring Framework", exact=True),
    Skill("Django", SOFTWARE, r"django"),
    Skill("Laravel", SOFTWARE, r"laravel"),
    Skill("Symfony", SOFTWARE, r"symfony"),
    Skill("Docker", SOFTWARE, r"docker"),
    Skill("Kubernetes", SOFTWARE, r"kubernetes|k8s"),
    Skill("Terraform", SOFTWARE, r"terraform"),
    Skill("Ansible", SOFTWARE, r"ansible"),
    Skill("Jenkins", SOFTWARE, r"jenkins"),
    Skill("Git", SOFTWARE, r"git|gitlab|github"),
    Skill("Linux", SOFTWARE, r"linux"),
    Skill("AWS", SOFTWARE, r"aws|amazon web services"),
    Skill("Azure", SOFTWARE, r"azure"),
    Skill("Google Cloud", SOFTWARE, r"google cloud|gcp"),
    Skill("Kafka", SOFTWARE, r"kafka"),
    Skill("Spark", SOFTWARE, r"apache spark|pyspark"),
    Skill("Databricks", SOFTWARE, r"databricks"),
    Skill("Snowflake", SOFTWARE, r"snowflake"),
    Skill("PostgreSQL", SOFTWARE, r"postgres(?:ql)?"),
    Skill("MySQL", SOFTWARE, r"mysql"),
    Skill("MongoDB", SOFTWARE, r"mongodb"),
    Skill("Oracle", SOFTWARE, r"Oracle|ORACLE", exact=True),
    Skill("Machine learning", SOFTWARE, r"machine learning|maschinelles lernen"),
    Skill("Power BI", SOFTWARE, r"power ?bi"),
    Skill("Tableau", SOFTWARE, r"Tableau(?! de)", exact=True),
    Skill("DevOps", SOFTWARE, r"devops"),
    Skill("Scrum", SOFTWARE, r"scrum"),
    Skill(
        "Agile",
        SOFTWARE,
        r"[Aa]gile (?:methods?|methodolog\w+|teams?|coach|working|software\w*|development"
        r"|project\w*|environment)|[Aa]giler? (?:Methoden|Softwareentwicklung|Arbeitsweise)"
        r"|m[ée]thodes? agiles?|metodyk\w+ [Aa]gile",
        exact=True,
    ),
    Skill("Jira", SOFTWARE, r"jira"),
    Skill(
        "Cybersecurity",
        SOFTWARE,
        r"cyber ?security|cybers[ée]curit[ée]|cybersicherheit|cyberbezpiecze\w+",
    ),
    Skill("SAP", SOFTWARE, r"sap"),
    Skill("Salesforce", SOFTWARE, r"salesforce"),
    Skill("ServiceNow", SOFTWARE, r"servicenow"),
    Skill("SharePoint", SOFTWARE, r"sharepoint"),
    Skill("CRM", SOFTWARE, r"crm"),
    Skill("ERP", SOFTWARE, r"erp"),
    Skill("Excel", SOFTWARE, r"(?:MS |Microsoft |MS-)?Excel", exact=True),
    Skill("AutoCAD", SOFTWARE, r"auto ?cad"),
    Skill("SolidWorks", SOFTWARE, r"solidworks"),
    Skill("CATIA", SOFTWARE, r"catia"),
    Skill("Revit", SOFTWARE, r"revit"),
    Skill("BIM", SOFTWARE, r"bim"),
    # A dollar amount can follow CAD. Then it's the currency.
    Skill("CAD", SOFTWARE, r"CAD(?!\s?\$?\d)", exact=True),
    Skill("SEO", SOFTWARE, r"seo"),
    Skill("Photoshop", SOFTWARE, r"photoshop"),
    Skill("Figma", SOFTWARE, r"figma"),
    Skill("InDesign", SOFTWARE, r"indesign"),
    Skill("WordPress", SOFTWARE, r"wordpress"),
    Skill("Google Analytics", SOFTWARE, r"google analytics"),
)
