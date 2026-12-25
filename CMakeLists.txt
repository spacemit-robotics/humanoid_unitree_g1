cmake_minimum_required(VERSION 3.16)
project(humanoid_unitree_g1)

option(G1_INSTALL_MEDIAMTX "Install the gateway for the optional G1 web camera preview" ON)
if(G1_INSTALL_MEDIAMTX)
    include(cmake/InstallMediaMTX.cmake)
endif()

install(PROGRAMS
    scripts/configure_g1_realtime.py
    scripts/install_g1_service.py
    scripts/run_g1.sh
    scripts/g1_policy_preview.py
    scripts/run_camera_gateway.py
    scripts/run_hmi_tui_g1.sh
    scripts/run_driver_g1.sh
    scripts/run_control_g1.sh
    scripts/run_hmi_g1.sh
    scripts/run_sim2sim_g1.sh
    scripts/download_models_g1.sh
    DESTINATION bin
)

install(FILES services/g1.service.in DESTINATION share/humanoid_unitree_g1)
install(FILES services/70-g1-gamepad-rumble.rules DESTINATION share/humanoid_unitree_g1)

# Optional Omni Agent services. Only the navigation server needs ROS 2 at runtime.
install(FILES
    integrations/omni_agent/g1_agent.py
    integrations/omni_agent/g1_core.py
    integrations/omni_agent/g1_nav_places.yaml
    integrations/omni_agent/g1_navigation_server.launch.py
    integrations/omni_agent/g1_site.py
    integrations/omni_agent/robot.toml
    integrations/omni_agent/deepseek.toml
    integrations/omni_agent/body.json
    DESTINATION share/humanoid_unitree_g1/omni_agent)
install(PROGRAMS
    integrations/omni_agent/g1_navigation_server.py
    integrations/omni_agent/g1_navigation_client.py
    DESTINATION share/humanoid_unitree_g1/omni_agent)
install(DIRECTORY integrations/omni_agent/g1_runtime DESTINATION share/humanoid_unitree_g1/omni_agent
    FILES_MATCHING PATTERN "*.py" PATTERN "__pycache__" EXCLUDE)
