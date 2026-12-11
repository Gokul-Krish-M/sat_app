import 'package:flutter/material.dart';

/// Search box for an AppBar's `bottom`; calls [onChanged] with the trimmed text.
class SearchBarBottom extends StatefulWidget implements PreferredSizeWidget {
  const SearchBarBottom({super.key, required this.hint, required this.onChanged});
  final String hint;
  final ValueChanged<String> onChanged;

  @override
  Size get preferredSize => const Size.fromHeight(64);

  @override
  State<SearchBarBottom> createState() => _SearchBarBottomState();
}

class _SearchBarBottomState extends State<SearchBarBottom> {
  final _c = TextEditingController();

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.fromLTRB(12, 0, 12, 10),
        child: TextField(
          controller: _c,
          onChanged: (v) {
            setState(() {}); // show / hide the clear button
            widget.onChanged(v.trim());
          },
          textInputAction: TextInputAction.search,
          decoration: InputDecoration(
            hintText: widget.hint,
            prefixIcon: const Icon(Icons.search),
            suffixIcon: _c.text.isEmpty
                ? null
                : IconButton(
                    tooltip: 'Clear',
                    icon: const Icon(Icons.close),
                    onPressed: () {
                      _c.clear();
                      setState(() {});
                      widget.onChanged('');
                    },
                  ),
            isDense: true,
            filled: true,
            border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(28), borderSide: BorderSide.none),
          ),
        ),
      );
}

/// Case-insensitive "contains" over several fields; an empty query matches everything.
bool matchesQuery(String query, Iterable<String?> fields) {
  if (query.isEmpty) return true;
  final q = query.toLowerCase();
  return fields.any((f) => f != null && f.toLowerCase().contains(q));
}
