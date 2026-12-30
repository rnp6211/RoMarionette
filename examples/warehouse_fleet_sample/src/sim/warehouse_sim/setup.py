from glob import glob

from setuptools import setup

package_name = "warehouse_sim"

setup(
    name=package_name,
    version="0.1.0",
    packages=[package_name],
    data_files=[
        ("share/ament_index/resource_index/packages", [f"resource/{package_name}"]),
        (f"share/{package_name}", ["package.xml"]),
        (f"share/{package_name}/launch", glob("launch/*.launch.py")),
        (f"share/{package_name}/worlds", glob("worlds/*.sdf")),
    ],
    install_requires=["setuptools"],
    entry_points={
        "console_scripts": [
            "sim_topic_mux_node = warehouse_sim.sim_topic_mux_node:main",
        ],
    },
    zip_safe=True,
    maintainer="Marionette Maintainers",
    maintainer_email="dev@example.com",
    description="Gazebo Fortress simulation package for the warehouse fleet sample.",
    license="Apache-2.0",
)
