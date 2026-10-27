"""Insert fake mentors/mentees into data.db for testing. Safe to re-run (skips existing emails).

    python3 seed_test_data.py
"""
import json
import secrets

from app import db

MENTORS = [
    dict(name="Dr. Priya Raman", email="priya.raman@example.edu", field="Computational biology, genomics lab PI",
         capacity=2,
         expertise="Genomics, bioinformatics, computational biology, and getting started in a wet lab or "
                   "computational research group. Can help with Python/R for biological data and grad school applications in biology.",
         style="Structured and encouraging. Biweekly meetings with a clear agenda, and I like mentees to bring a concrete question each time.",
         preferences="Especially excited to mentor women considering research careers in biology."),
    dict(name="Dr. Marcus Webb", email="marcus.webb@example.edu", field="Robotics and machine learning engineer",
         capacity=2,
         expertise="Robotics, embedded systems, machine learning, computer vision, and building hardware projects. "
                   "Can advise on engineering internships and research in AI.",
         style="Hands-on and project-based. I prefer working through a small build together over long talks.",
         preferences=""),
    dict(name="Dr. Elena Rossi", email="elena.rossi@example.edu", field="Materials science and nanotechnology professor",
         capacity=1,
         expertise="Materials science, chemistry, nanotechnology, lab safety and research skills, and making the leap from "
                   "undergrad chemistry/physics to a research career.",
         style="Patient, listens first. Good for people who feel unsure they belong in the lab.",
         preferences="Happy to work with first-generation students."),
    dict(name="Dr. Hannah Okafor", email="hannah.okafor@example.edu", field="Climate scientist, environmental data modeling",
         capacity=2,
         expertise="Climate modeling, environmental science, data analysis and statistics, GIS, and science communication. "
                   "Can help with research in sustainability and with policy-adjacent STEM careers.",
         style="Collaborative and flexible. Monthly check-ins plus quick questions over email.",
         preferences=""),
    dict(name="Sam Lee", email="sam.lee@example.edu", field="Senior software engineer at a tech company",
         capacity=1,
         expertise="Software engineering careers, algorithms and data structures, technical interviews, "
                   "navigating industry vs grad school, and negotiating first offers.",
         style="Direct and practical. Mock interviews, resume feedback, honest career advice.",
         preferences="Great fit for students who are deciding between industry and a PhD."),
]

MENTEES = [
    # clear single fits
    dict(name="Ana Torres", email="ana.torres@example.edu", major="Biology", year="Sophomore",
         interests="Genomics and bioinformatics. I loved my intro bio lab and want to learn to analyze DNA sequencing data.",
         goals="A mentor who can help me find undergraduate research and learn the computational side of biology.",
         preferences="Would love a woman mentor in the field."),
    dict(name="Jordan Kim", email="jordan.kim@example.edu", major="Electrical Engineering", year="Junior",
         interests="Robotics and embedded systems. I build small robots in my dorm and want to get into machine learning for perception.",
         goals="Advice on projects, internships in robotics, and how to level up my skills.",
         preferences=""),
    dict(name="Maya Patel", email="maya.patel@example.edu", major="Chemistry", year="First-year",
         interests="Chemistry and materials science, especially nanotechnology. I'm not sure I'm cut out for research yet.",
         goals="Someone patient who can help me feel like I belong in a lab and understand what research is like.",
         preferences="First-generation college student, a mentor who gets that would be great."),
    dict(name="Chloe Nguyen", email="chloe.nguyen@example.edu", major="Environmental Science", year="Senior",
         interests="Climate science, environmental data, and sustainability. I'm doing a thesis on regional temperature trends.",
         goals="Guidance on grad school in climate science and how to present my research.",
         preferences=""),
    dict(name="Ethan Brooks", email="ethan.brooks@example.edu", major="Computer Science", year="Junior",
         interests="Software engineering, algorithms, and technical interviews. Torn between getting a job after graduation and doing a PhD.",
         goals="Practical career advice, mock interviews, and an honest take on industry vs grad school.",
         preferences=""),
    # competing for the same mentor (Priya has 2 spots, 3 want her)
    dict(name="Fatima Hassan", email="fatima.hassan@example.edu", major="Biochemistry", year="Junior",
         interests="Genomics, computational biology, and learning bioinformatics with Python.",
         goals="A research mentor in computational biology and help applying to PhD programs in biology.",
         preferences="Prefer a woman mentor."),
    dict(name="Leo Martin", email="leo.martin@example.edu", major="Biology", year="First-year",
         interests="Biology in general, maybe genetics. Haven't picked a direction.",
         goals="Someone to explain what research looks like and how to get into a lab.",
         preferences=""),
    # ambiguous / spans two mentors
    dict(name="Sofia Rivera", email="sofia.rivera@example.edu", major="Computer Science and Biology", year="Sophomore",
         interests="Machine learning applied to biology, like protein structure prediction and medical data.",
         goals="A mentor who understands both AI and biology and can help me pick between the two.",
         preferences="Women in STEM mentors especially."),
    dict(name="Noah Fischer", email="noah.fischer@example.edu", major="Statistics", year="Graduate",
         interests="Machine learning for climate and weather prediction, data science, and environmental modeling.",
         goals="Research guidance and advice on a career that mixes AI with climate science.",
         preferences=""),
    # outlier: no mentor in the pool covers this
    dict(name="Zara Ahmed", email="zara.ahmed@example.edu", major="Physics", year="Sophomore",
         interests="Astrophysics and cosmology. I want to work with telescope data and learn about black holes.",
         goals="Advice on becoming an astronomer and finding summer research programs.",
         preferences=""),
]


def insert(role, row):
    data = dict(row)
    email = data["email"]
    with db.conn() as c:
        if c.execute("SELECT 1 FROM participants WHERE email=?", (email,)).fetchone():
            return False
        c.execute("INSERT INTO participants(role,email,code,data,created_at) VALUES(?,?,?,?,?)",
                  (role, email, secrets.token_hex(3), json.dumps(data), db.now_iso()))
    return True


if __name__ == "__main__":
    db.init()
    added = sum(insert("mentor", m) for m in MENTORS) + sum(insert("mentee", m) for m in MENTEES)
    print(f"added {added} participants ({len(MENTORS)} mentors, {len(MENTEES)} mentees; "
          f"total mentor capacity {sum(m['capacity'] for m in MENTORS)})")
