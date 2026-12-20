# MLO Object Editor

Remove props and pieces of interior geometry from editable FiveM resources in Blender. Pick an object or wall, review its geometry and collision, then export an edited resource for testing.

## Requirements

- Blender 5.3 on Windows and [Sollumz 2.9.1 or newer](https://github.com/Sollumz/Sollumz/releases), with Sollumz’s required dependencies installed.
- A FiveM resource folder with `fxmanifest.lua` (or `__resource.lua`) and a `stream` directory containing the assets you want to edit.
- For placed objects and the CodeWalker conversion path, put `CodeWalker.Core.dll`, `SharpDX.dll`, and `SharpDX.Mathematics.dll` in a local folder. Use the .NET Standard assemblies from [CodeWalker.Core 1.0.3](https://www.nuget.org/packages/CodeWalker.Core/1.0.3), [SharpDX 4.2.0](https://www.nuget.org/packages/SharpDX/4.2.0), and [SharpDX.Mathematics 4.2.0](https://www.nuget.org/packages/SharpDX.Mathematics/4.2.0). NuGet packages can be opened as ZIP archives.

## Install

1. Install and enable Sollumz in Blender.
2. In **Edit → Preferences → Add-ons**, choose **Install from Disk**, select `MLOObjectEditor-2.0.0.zip` from [Releases](https://github.com/Brqxox/mlo-object-editor/releases), and enable the add-on. If you downloaded the source, ZIP the add-on package directory itself so its `__init__.py` sits one directory below the archive root. [Blender add-on installation](https://docs.blender.org/manual/en/5.3/advanced/extensions/addons.html)
3. Open a 3D Viewport, press **N**, and open **MLO Objects** from the sidebar. Choose the resource folder. Under **Settings**, select the folder containing your three CodeWalker DLLs if you use that path. Direct `.ydr` and `.ybn` import and export also works with [Sollumz’s PyMateria support](https://github.com/Sollumz/Sollumz/releases/tag/v2.8.0).

## Remove an object or wall

1. In the sidebar, point to your drawable (`.ydr`) and, where applicable, its separate collision file (`.ybn`). Then click **Load Resource**.
2. Use **Pick Objects** to select a piece of a drawable or **Pick Walls** to select a wall. Click the target in the viewport. Where the object is a placed prop, select its `.ytyp` or `.ymap` and click **Load Placed Objects** to load instances from the resource. Set **MLO Archetype** under Settings if the YTYP contains several interiors.
3. Click **Preview Cut** and check the selected geometry and highlighted collision. Click **Apply Cut** when the selection matches your intent.
4. Click **Export FiveM Resource** and choose a fresh output folder. In FiveM, verify the edited area from both sides and check adjoining geometry, collision, and room visibility.

## How the edit works

- An object modeled inside a drawable is edited as geometry. Imported mesh components can share vertices or be split into surfaces, so inspect the highlight before applying a cut.
- A placed object is an instance in a map or interior definition. Locally streamed drawables show as meshes and unavailable drawables show as wire markers. An instance removal leaves its shared model available to other instances. YMAP entries with LOD parents or children need separate editing.
- Static collision can live in its own `.ybn`. Select the file that covers the target and review the collision preview. Object mode removes a matching collision component as a unit. Collision shared with the floor stays in place for a separate edit. Collision baked into a wider building or terrain asset may need a separate edit. An opening between MLO rooms can also require a portal update. [Cfx collision editing guide](https://docs.fivem.net/docs/assets-manual/beginner-series/part-5/) · [Sollumz room and portal guide](https://docs.sollumz.org/tutorials/creating-interiors)

## License

Copyright (c) 2026 Brqxox.

Licensed under the GNU General Public License, version 3 or later. See [LICENSE](LICENSE) for the terms, including how to keep copyright notices and provide corresponding source when distributing modified versions.

The repository contains the add-on source. Install Blender, Sollumz, and CodeWalker separately and supply your own resource files. Third-party binaries, game assets, maps, and demo exports are kept outside the repository.
