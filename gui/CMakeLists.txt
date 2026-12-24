cmake_minimum_required(VERSION 3.21)
project(appinstall-gui VERSION 22.32 LANGUAGES CXX)
find_package(uikit REQUIRED)
include(GNUInstallDirs)

add_executable(appinstall-gui main.cpp backend.cpp ui.cpp icons.cpp operations.cpp common.cpp dialogs.cpp
  store_page.cpp details_page.cpp installed_page.cpp updates_page.cpp cleanup_page.cpp antivirus_page.cpp
  repos_page.cpp extensions_page.cpp local_page.cpp)
target_link_libraries(appinstall-gui PRIVATE uikit::uikit)
target_compile_features(appinstall-gui PRIVATE cxx_std_20)
# The window uses the AppInstall desktop entry (shipped by the appinstall package), so docks show its icon.
target_compile_definitions(appinstall-gui PRIVATE UIKIT_DESKTOP_ID="es.inled.AppInstall")
install(TARGETS appinstall-gui RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR})
